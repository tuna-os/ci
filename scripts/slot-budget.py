#!/usr/bin/env python3
"""Slot-budget measurement (issue #26). Read-only.

Per repo and workflow, over a --days window: runs, hosted jobs,
jobs/run (median, p90) and hosted runner-minutes. Org-wide: peak
concurrent hosted jobs (sweep-line over job started_at/completed_at),
the timestamp of the peak, time-weighted p95 concurrency, and
headroom vs --cap (default 180).

Self-hosted jobs are excluded from jobs, minutes and concurrency: a job
is self-hosted if its labels contain 'self-hosted' or its
runner_group_name is set and not 'GitHub Actions'.

Usage: scripts/slot-budget.py [--org tuna-os] [--repos a,b] [--days 7]
                              [--cap 180] [--json]
       scripts/slot-budget.py --jobs-file jobs.jsonl [--json]
Offline input: one JSON object per line with repo, workflow, run_id,
started_at, completed_at, optional labels (list) and runner_group_name.
A run with no hosted jobs may be given as a line with only repo,
workflow and run_id.
Exit 2 if any read failed (partial results are still printed).
Needs `gh` (read-only) for live mode. Stdlib only.
"""
import argparse, collections, datetime as dt, json, math, statistics, subprocess, sys, time

DEFAULT_REPOS = ("tuna-desktop,installer,tunaOS,tuna-mail,spindle,"
                 "escape-hatch,gtk-office-suite,tunaos-packages")
HOSTED_GROUP = "GitHub Actions"
RETRY_DELAYS = (2, 5, 10)


class FetchError(Exception):
    """A gh/API fetch failed; results would be incomplete."""


def ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def is_hosted(j):
    if "self-hosted" in (j.get("labels") or []):
        return False
    return (j.get("runner_group_name") or HOSTED_GROUP) == HOSTED_GROUP


def has_interval(j):
    return bool(j.get("started_at") and j.get("completed_at"))


def minutes(j):
    return max(0.0, (ts(j["completed_at"]) - ts(j["started_at"])).total_seconds() / 60)


def pct(vals, p):
    if not vals:
        return 0.0
    v = sorted(vals)
    return v[min(len(v) - 1, max(0, math.ceil(p / 100 * len(v)) - 1))]


def sweep(jobs):
    """Return (peak, peak_time, p95, segments). Intervals are half-open
    [start, end): a job ending when another starts does not overlap it.
    p95 is time-weighted over the span first start .. last end."""
    ev = []
    for j in jobs:
        if has_interval(j) and is_hosted(j):
            s, e = ts(j["started_at"]), ts(j["completed_at"])
            if e > s:
                ev += [(s, 1), (e, -1)]
    ev.sort(key=lambda x: (x[0], x[1]))  # ends (-1) before starts (+1)
    level, peak, peak_t, segs, prev = 0, 0, None, [], None
    for t, d in ev:
        if prev is not None and t > prev and level:
            segs.append((level, (t - prev).total_seconds()))
        level += d
        if level > peak:
            peak, peak_t = level, t
        prev = t
    total = sum(w for _, w in segs)
    p95, acc = 0, 0.0
    for lv, w in sorted(segs):
        acc += w
        p95 = lv
        if acc >= 0.95 * total:
            break
    return peak, peak_t, p95


def headroom(peak, cap):
    left = cap - peak
    return left, (left / cap * 100 if cap else 0.0)


def aggregate(jobs, cap=180):
    """jobs: iterable of job dicts (see module doc)."""
    jobs = list(jobs)
    runs = collections.defaultdict(lambda: {"jobs": 0, "min": 0.0})
    for j in jobs:
        r = runs[(j["repo"], j.get("workflow", "?"), j["run_id"])]
        if has_interval(j) and is_hosted(j):
            r["jobs"] += 1
            r["min"] += minutes(j)

    def summarize(keys):
        c = [v["jobs"] for k, v in runs.items() if keys(k)]
        return {"runs": len(c), "jobs": sum(c),
                "jobs_per_run_median": statistics.median(c) if c else 0,
                "jobs_per_run_p90": pct(c, 90),
                "hosted_min": round(sum(v["min"] for k, v in runs.items() if keys(k)), 1)}

    repos = sorted({k[0] for k in runs})
    out = {"repos": {}, "workflows": {}}
    for repo in repos:
        out["repos"][repo] = summarize(lambda k, repo=repo: k[0] == repo)
    for repo, wf in sorted({k[:2] for k in runs}):
        out["workflows"][f"{repo}/{wf}"] = summarize(
            lambda k, repo=repo, wf=wf: k[:2] == (repo, wf))
    peak, peak_t, p95 = sweep(jobs)
    left, left_pct = headroom(peak, cap)
    p95_left, _ = headroom(p95, cap)
    out["org"] = {"cap": cap, "peak": peak,
                  "peak_at": peak_t.isoformat() if peak_t else None,
                  "p95": p95, "headroom": left,
                  "headroom_pct": round(left_pct, 1), "p95_headroom": p95_left,
                  **summarize(lambda k: True)}
    return out


def table(title, rows):
    out = [f"### {title}", "",
           "| name | runs | jobs | jobs/run median | jobs/run p90 | hosted runner-min |",
           "|---|---|---|---|---|---|"]
    for n, s in rows.items():
        out.append(f"| {n} | {s['runs']} | {s['jobs']} | {s['jobs_per_run_median']} "
                   f"| {s['jobs_per_run_p90']} | {s['hosted_min']} |")
    return "\n".join(out)


def render(a):
    o = a["org"]
    return "\n\n".join([
        "### Org-wide hosted concurrency\n\n"
        f"- cap: {o['cap']}\n- peak concurrent hosted jobs: {o['peak']} "
        f"(at {o['peak_at']})\n- p95 concurrency (time-weighted): {o['p95']}\n"
        f"- headroom at peak: {o['headroom']} slots ({o['headroom_pct']}%)\n"
        f"- headroom at p95: {o['p95_headroom']} slots",
        table("Per repo", a["repos"]), table("Per workflow", a["workflows"])])


def gh(path):
    for delay in (*RETRY_DELAYS, None):
        r = subprocess.run(["gh", "api", path], capture_output=True, text=True)
        if not r.returncode:
            break
        e = r.stderr.lower()
        if delay is None or not ("http 5" in e or "timeout" in e or "timed out" in e):
            raise FetchError(f"gh api {path}: {r.stderr.strip() or r.returncode}")
        time.sleep(delay)
    try:
        return json.loads(r.stdout)
    except ValueError as e:
        raise FetchError(f"gh api {path}: bad JSON: {e}")


def paged(path, key):
    out, page = [], 1
    while True:
        sep = "&" if "?" in path else "?"
        d = gh(f"{path}{sep}per_page=100&page={page}")
        items = d.get(key, [])
        out += items
        if len(items) < 100:
            return out
        page += 1


def live_jobs(org, repo, days, errors):
    today = dt.datetime.now(dt.timezone.utc).date()
    runs = {}
    for i in range(days + 1):  # one query per UTC day (API caps each query)
        day = (today - dt.timedelta(days=i)).isoformat()
        try:
            for r in paged(f"repos/{org}/{repo}/actions/runs?status=completed&created={day}",
                           "workflow_runs"):
                runs.setdefault(r["id"], r)
        except FetchError as e:
            errors.append(str(e))
    for r in runs.values():
        base = {"repo": repo, "workflow": r.get("name", "?"), "run_id": r["id"]}
        try:
            js = paged(f"repos/{org}/{repo}/actions/runs/{r['id']}/jobs", "jobs")
        except FetchError as e:
            errors.append(str(e))
            continue
        yield base
        for j in js:
            yield {**base, "started_at": j.get("started_at"),
                   "completed_at": j.get("completed_at"),
                   "labels": j.get("labels"),
                   "runner_group_name": j.get("runner_group_name")}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--org", default="tuna-os")
    ap.add_argument("--repos", default=DEFAULT_REPOS)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--cap", type=int, default=180)
    ap.add_argument("--jobs-file", help="offline JSONL input (see module doc)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    errors, jobs = [], []
    if args.jobs_file:
        with open(args.jobs_file) as f:
            jobs = [json.loads(line) for line in f if line.strip()]
    else:
        for repo in filter(None, args.repos.split(",")):
            jobs += live_jobs(args.org, repo, args.days, errors)
    a = aggregate(jobs, args.cap)
    print(json.dumps(a, indent=2) if args.json else render(a))
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
