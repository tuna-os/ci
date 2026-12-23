#!/usr/bin/env python3
"""Stop AWS runners before the AWS credits run out. Decision 0009.

Runs every 10 minutes on karnataka (aws/spend-guard/*.timer) and does not use
AWS at all, so it still works when the AWS side is late, wrong or signed out.

Each run:
  1. lists the live RunsOn machines from GitHub, repository by repository;
  2. adds (machines x hours since the last run x price) to a running total;
  3. warns if, at the recent pace, the credits end before the planned date;
  4. warns if the month is heading over the monthly budget, or is over it;
  5. at the stop level, or shortly before the credits expire, deletes every
     repository variable that sends jobs to AWS. Jobs then use GitHub-hosted
     runners. Jobs already running are left to finish.

Usage: aws-spend-guard.py --init USD      start counting from USD spent
       aws-spend-guard.py                 one check (the timer runs this)
       aws-spend-guard.py --set-spent USD correct the total to the AWS bill
       aws-spend-guard.py --status        print the figures; change nothing
       aws-spend-guard.py --resume        put the deleted variables back
       add --dry-run to a check to print what it would do

Config: ~/.config/aws-spend-guard.json (not in this repository; an example is
in aws/spend-guard/config.example.json). Alerts go to NTFY_SERVER/NTFY_TOPIC.
Needs `gh`. Stdlib only. Exit 1 when a check could not be completed.
"""
import argparse, concurrent.futures as cf, datetime as dt, json, os
import pathlib, re, subprocess, sys, urllib.request

HOME = pathlib.Path.home()
CONFIG = HOME / ".config/aws-spend-guard.json"
STATE = HOME / ".local/state/aws-spend-guard/state.json"
UTC = dt.timezone.utc
GAP_HOURS = 0.5        # longer than this without a check counts as a gap
FAILS_BEFORE_ALERT = 3
# US dollars per hour, a little above what jobs reported on 2026-12-22.
RATES = {"chain-amd64": 0.50, "chain-arm64": 0.50, "bst-amd64": 0.50,
         "kvm-amd64": 0.30, "small-amd64": 0.10, "konflux-amd64": 0.55,
         # No job yet: near the on-demand price of the dearer family, not spot.
         "gpu-amd64": 0.90}
# Unknown pool, or a job that changes the machine type (measured: $1.05).
OTHER_RATE = 1.10


class GhError(Exception):
    """GitHub could not be read or changed."""


def gh(*args):
    try:
        p = subprocess.run(["gh", "api", *args], capture_output=True,
                           text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GhError(f"gh did not run: {e}") from e
    if p.returncode:
        raise GhError((p.stderr or p.stdout).strip()[:300])
    return p.stdout


def lines(text):
    return [json.loads(x) for x in text.splitlines() if x.strip()]


def rate(labels):
    """Hourly price of one machine from its runs-on=... label."""
    for label in labels:
        if label.startswith("runs-on="):
            parts = label.split("/")[1:]
            if len(parts) == 1 and parts[0].startswith("runner="):
                return RATES.get(parts[0][len("runner="):], OTHER_RATE)
    return OTHER_RATE


def list_repos(org):
    out = gh("--paginate", f"orgs/{org}/repos?per_page=100", "--jq",
             ".[]|select(.archived|not)|.name|tojson")
    return lines(out)


def live_machines(org, repo):
    """Prices of the RunsOn machines online for one repository."""
    try:
        out = gh("--paginate",
                 f"repos/{org}/{repo}/actions/runners?per_page=100", "--jq",
                 ".runners[]|{name,status,labels:[.labels[].name]}|tojson")
    except GhError as e:
        if "404" in str(e):  # Actions is off for this repository
            return []
        raise
    return [rate(r["labels"]) for r in lines(out)
            if r["name"].startswith("runs-on--") and r["status"] == "online"]


def each(fn, items):
    """fn over items, 8 at a time -> ({item: result}, {item: error})."""
    good, bad = {}, {}
    with cf.ThreadPoolExecutor(8) as pool:
        jobs = {pool.submit(fn, i): i for i in items}
        for job in cf.as_completed(jobs):
            try:
                good[jobs[job]] = job.result()
            except (GhError, ValueError) as e:
                bad[jobs[job]] = str(e)
    return good, bad


def is_switch(value):
    """True for a variable value that sends jobs to AWS."""
    return bool(re.match(r"runs-on($|=)|runner=", value.strip()))


def switches(org, repo):
    try:
        out = gh("--paginate",
                 f"repos/{org}/{repo}/actions/variables?per_page=30", "--jq",
                 ".variables[]|{name,value}|tojson")
    except GhError as e:
        if "404" in str(e):
            return []
        raise
    return [v for v in lines(out) if is_switch(v["value"])]


def spent(state):
    return (state["spent_before"] + sum(state["days"].values())
            + sum(state.get("corrections", {}).values()))


def judge_month(cfg, state, now):
    """This month so far, and where it ends at the recent pace."""
    month = now.strftime("%Y-%m")
    used = sum(v for d, v in state["days"].items() if d.startswith(month))
    used += state.get("corrections", {}).get(month, 0.0)
    if state["started"].startswith(month):
        used += state["spent_before"]
    end = dt.datetime(now.year + now.month // 12, now.month % 12 + 1, 1,
                      tzinfo=UTC)
    left = (end - now).total_seconds() / 86400
    per_day, budget = pace(state, now), cfg["monthly_budget_usd"]
    forecast = used + per_day * left
    over = warn = None
    if used > budget:
        over = (f"This month is over budget: about ${used:,.0f} of "
                f"${budget:,.0f} used, with {left:.0f} days to go. At "
                f"${per_day:,.0f} a day it ends near ${forecast:,.0f}. "
                "Nothing is turned off for this.")
    elif forecast > budget:
        warn = (f"This month is heading for about ${forecast:,.0f}, over the "
                f"${budget:,.0f} budget. Used so far: ${used:,.0f}, now "
                f"${per_day:,.0f} a day. To stay inside, spend at most "
                f"${(budget - used) / max(left, 1):,.0f} a day.")
    return {"spent": used, "budget": budget, "forecast": forecast,
            "over": over, "warn": warn}


def add_spend(state, now, per_hour, fixed_per_day):
    """Charge the time since the last check at the current price per hour."""
    last = dt.datetime.fromisoformat(state["last_check"])
    hours = max(0.0, (now - last).total_seconds() / 3600)
    if hours > GAP_HOURS:  # nobody looked: assume at least the usual pace
        per_hour = max(per_hour, pace(state, now) / 24 - fixed_per_day / 24)
    usd = hours * (per_hour + fixed_per_day / 24)
    day = now.date().isoformat()
    state["days"][day] = state["days"].get(day, 0.0) + usd
    state["last_check"] = now.isoformat()
    return usd


def pace(state, now):
    """Average dollars a day over the last 7 days, or since the start."""
    begin = max(dt.datetime.fromisoformat(state["started"]),
                now - dt.timedelta(days=7))
    # Days are whole buckets, so start at the first bucket that counts.
    first = begin.date().isoformat()
    total = sum(v for d, v in state["days"].items() if d >= first)
    start = max(dt.datetime.fromisoformat(state["started"]),
                dt.datetime.combine(begin.date(), dt.time(), UTC))
    return total / max(1.0, (now - start).total_seconds() / 86400)


def utc_date(text):
    return dt.datetime.combine(dt.date.fromisoformat(text), dt.time(), UTC)


def judge(cfg, state, now):
    """-> dict with the figures and the decision: stop reason or warning."""
    used, per_day = spent(state), pace(state, now)
    stop_at = cfg["credit_usd"] * cfg["stop_percent"] / 100
    left = stop_at - used
    until = utc_date(cfg["must_last_until"])
    days = left / per_day if per_day > 0 else 3650
    empty = now + dt.timedelta(days=min(max(days, 0), 3650))
    stop = warn = None
    if left <= 0:
        stop = (f"about ${used:,.0f} of the credits is used; "
                f"the stop level is ${stop_at:,.0f}")
    elif now >= utc_date(cfg["credits_expire"]) - dt.timedelta(days=3):
        stop = f"the credits expire on {cfg['credits_expire']}"
    elif now < until and empty < until:
        allowed = left / max(1.0, (until - now).total_seconds() / 86400)
        warn = (f"At ${per_day:,.0f} a day the credits reach the stop level "
                f"on {empty.date()}, before {cfg['must_last_until']}. To last, "
                f"spend at most ${allowed:,.0f} a day. Used so far: about "
                f"${used:,.0f}.")
    return {"spent": used, "per_day": per_day, "stop_at": stop_at,
            "reaches_stop": empty.date().isoformat(), "stop": stop,
            "warn": warn, "month": judge_month(cfg, state, now)}


def notify(title, text, urgent=False):
    print(f"{title}: {text}")
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        raise RuntimeError("NTFY_TOPIC is not set, so nobody was told")
    server = os.environ.get("NTFY_SERVER") or "https://ntfy.sh"
    req = urllib.request.Request(
        f"{server}/{topic}", data=text.encode(),
        headers={"Title": title, "Priority": "urgent" if urgent else "high"})
    urllib.request.urlopen(req, timeout=20).close()


def once_a_day(state, kind, now, days=1):
    """True if this alert was not sent in the last `days` days."""
    last = state["alerts"].get(kind)
    if last and (now.date() - dt.date.fromisoformat(last)).days < days:
        return False
    state["alerts"][kind] = now.date().isoformat()
    return True


def turn_off(cfg, state, save):
    """Delete every AWS switch; remember them for --resume. -> (done, bad)"""
    org = cfg["org"]
    found, bad = each(lambda r: switches(org, r), list_repos(org))
    done = []
    for repo, variables in sorted(found.items()):
        for v in variables:
            entry = {"repo": repo, **v}
            if entry not in state["removed"]:
                state["removed"].append(entry)
                save(state)  # before deleting, so that it can be put back
            try:
                gh("-X", "DELETE",
                   f"repos/{org}/{repo}/actions/variables/{v['name']}")
                done.append(f"{repo} {v['name']}")
            except GhError as e:
                bad[repo] = str(e)
    return done, bad


def read(path):
    return json.loads(path.read_text())


def write_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
    os.replace(tmp, STATE)


def new_state(usd, now):
    return {"spent_before": usd, "days": {}, "started": now.isoformat(),
            "last_check": now.isoformat(), "alerts": {}, "removed": [],
            "prices": {}, "failures": 0}


def check(cfg, state, now, dry=False):
    save = (lambda s: None) if dry else write_state
    tell = (lambda t, m, urgent=False: print(f"[dry run] {t}: {m}")) \
        if dry else notify
    org = cfg["org"]
    try:
        good, bad = each(lambda r: live_machines(org, r), list_repos(org))
    except GhError as e:
        bad = {"list of repositories": str(e)}
        good = {r: [p] for r, p in state["prices"].items()}
    prices = {r: sum(p) for r, p in good.items() if p}
    for repo in bad:  # unreadable: assume what ran there last time still runs
        if repo in state["prices"]:
            prices[repo] = state["prices"][repo]
    state["prices"] = prices
    add_spend(state, now, sum(prices.values()), cfg["fixed_usd_per_day"])
    state["failures"] = state["failures"] + 1 if bad else 0
    # Save before anything below can fail: the total must never be lost.
    save(state)
    result = judge(cfg, state, now)
    ok = not bad
    if bad:
        print("could not read:", json.dumps(bad), file=sys.stderr)
        if state["failures"] >= FAILS_BEFORE_ALERT and \
                once_a_day(state, "failing", now):
            tell("AWS spend guard cannot see everything",
                 f"{state['failures']} checks in a row could not read: "
                 f"{', '.join(sorted(bad))}")
    if result["stop"]:
        if dry:
            print("[dry run] would turn AWS off:", result["stop"])
        else:
            done, failed = turn_off(cfg, state, save)
            ok = ok and not failed
            if done or failed or once_a_day(state, "stopped", now):
                notify("AWS runners are OFF",
                       f"Reason: {result['stop']}. Turned off now: "
                       f"{', '.join(done) or 'nothing new'}."
                       + (f" FAILED for: {', '.join(sorted(failed))}."
                          if failed else "")
                       + (f" Still running: {', '.join(sorted(prices))}."
                          if prices else ""), urgent=True)
    elif result["warn"] and once_a_day(state, "pace", now):
        tell("AWS credits will not last", result["warn"])
    month, name = result["month"], now.strftime("%Y-%m")
    if month["over"] and once_a_day(state, f"over {name}", now, 7):
        tell("AWS is over this month's budget", month["over"])
    elif month["warn"] and once_a_day(state, f"heading over {name}", now, 3):
        tell("AWS is heading over this month's budget", month["warn"])
    save(state)
    return ok, result


def resume(cfg, state):
    for v in list(state["removed"]):
        gh("-X", "POST", f"repos/{cfg['org']}/{v['repo']}/actions/variables",
           "-f", f"name={v['name']}", "-f", f"value={v['value']}")
        state["removed"].remove(v)
        write_state(state)
        print("back on:", v["repo"], v["name"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--init", type=float, metavar="USD")
    what.add_argument("--set-spent", type=float, metavar="USD")
    what.add_argument("--status", action="store_true")
    what.add_argument("--resume", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    now = dt.datetime.now(UTC)
    if a.init is not None:
        if STATE.exists():
            sys.exit(f"{STATE} exists; use --set-spent to correct the total")
        write_state(new_state(a.init, now))
        return 0
    try:
        cfg, state = read(CONFIG), read(STATE)
        judge(cfg, state, now)  # a broken config must fail loudly, here
    except (OSError, ValueError, KeyError, TypeError) as e:
        # Never start again from zero: that would forget what was spent.
        if not (a.status or a.dry_run):
            notify("AWS spend guard is broken", repr(e), urgent=True)
        sys.exit(f"cannot read config or state: {e!r}")
    if a.set_spent is not None:
        # Kept apart from the days, so that it does not distort the pace.
        fixes = state.setdefault("corrections", {})
        month = now.strftime("%Y-%m")
        fixes[month] = fixes.get(month, 0.0) + a.set_spent - spent(state)
        write_state(state)
    elif a.resume:
        if judge(cfg, state, now)["stop"]:
            sys.exit("still over the stop level: the next check would turn "
                     "it off again. Correct the config or --set-spent first.")
        resume(cfg, state)
    elif not a.status:
        try:
            ok, result = check(cfg, state, now, a.dry_run)
        except Exception as e:  # a guard that dies must not die quietly
            if not a.dry_run and once_a_day(state, "crashed", now):
                notify("AWS spend guard failed",
                       f"{e!r}. If it was turning AWS off, that may not have "
                       "happened. It tries again in 10 minutes.", urgent=True)
                write_state(state)
            raise
        print(json.dumps({**result, "running": state["prices"]}))
        return 0 if ok else 1
    print(json.dumps({**judge(cfg, state, now), "running": state["prices"],
                      "last_check": state["last_check"],
                      "removed": state["removed"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
