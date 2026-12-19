#!/usr/bin/env python3
"""Scheduled-workflow audit (issue #29).

Read-only: for each tuna-os repo and each workflow with `on: schedule`
reports cron expressions + UTC fire hours, push/pull_request overlap,
concurrency group (flagging `github.run_id`, which never limits), and
whether a skip-if-head-SHA-already-tested gate exists. Prints an org
summary. Never edits other repos (Hive-first).

Usage: scripts/schedule-audit.py [--repos a,b,c]
Requires `gh` authenticated (read-only) + network for raw files.
Stdlib only; parsing lives in pure functions (see tests/test_schedule_audit.py).
"""
import argparse, re, subprocess, urllib.request
from collections import Counter

DEFAULT_REPOS = ("tuna-desktop,installer,tunaOS,tuna-mail,spindle,"
                 "escape-hatch,gtk-office-suite,tunaos-packages,bst-ci,ci")


def gh_lines(path):
    r = subprocess.run(["gh", "api", path, "--jq", ".[].name"],
                       capture_output=True, text=True)
    return r.stdout.splitlines() if r.returncode == 0 else []


def fetch(repo, name):
    r = subprocess.run(
        ["gh", "api", f"repos/tuna-os/{repo}/contents/.github/workflows/{name}",
         "--jq", ".download_url"], capture_output=True, text=True)
    url = r.stdout.strip()
    if not url:
        return ""
    try:
        return urllib.request.urlopen(url, timeout=20).read().decode("utf8", "ignore")
    except Exception:
        return ""


def _strip_comment(line):
    return re.sub(r"\s+#.*$", "", line)


def on_block(txt):
    """Text of the top-level `on:` block (or inline value)."""
    m = re.search(r"^(?:on|'on'|\"on\"):[ \t]*\n((?:(?:[ \t]+.*|[ \t]*#.*|)\n?)+)", txt, re.M)
    if m:
        return m.group(1)
    m = re.search(r"^(?:on|'on'|\"on\"):[ \t]*(\S.*)$", txt, re.M)
    return m.group(1) if m else ""


def has_trigger(txt, name):
    blk = on_block(txt)
    return bool(re.search(rf"(?m)(?:^[ \t]+|^|[\[,{{]\s*){name}\s*(?::|,|\]|$)", blk))


def parse_crons(txt):
    return re.findall(r"""cron:\s*['"]([^'"]+)['"]""", on_block(txt))


def _field_values(field, lo, hi):
    out = set()
    for part in field.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
        if part in ("*", ""):
            a, b = lo, hi
        elif "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
        else:
            a = int(part)
            b = hi if step > 1 else a
        out.update(range(a, b + 1, step))
    return sorted(v for v in out if lo <= v <= hi)


def cron_hours(expr):
    """UTC hours (0-23) at which the cron fires."""
    f = expr.split()
    if len(f) < 2:
        return []
    return _field_values(f[1], 0, 23)


def is_hourly(expr):
    return len(cron_hours(expr)) == 24


def concurrency_groups(txt):
    groups = re.findall(r"(?m)^[ \t]*concurrency:[ \t]*\n[ \t]+group:[ \t]*(.+)$", txt)
    groups += re.findall(r"(?m)^[ \t]*concurrency:[ \t]*(?!\s*$)(?!group:)([^\n{]+)$", txt)
    groups += re.findall(r"(?m)^[ \t]*concurrency:[ \t]*\{[^}]*group:\s*([^,}]+)", txt)
    return [_strip_comment(g).strip().strip("'\"") for g in groups]


def bad_group(g):
    return "github.run_id" in g or "run_id" in g


def has_sha_gate(txt):
    return bool(re.search(r"(?m)^[ \t]*uses:[ \t]*\S*reusable-schedule-gate\.yml", txt)
                or re.search(r"gh\s+run\s+list[^\n]*--commit", txt)
                or re.search(r"actions/runs\?[^\n]*head_sha=", txt)
                or re.search(r"actions/workflows/[^\n]*runs[^\n]*head_sha", txt))


def audit(txt):
    crons = parse_crons(txt)
    groups = concurrency_groups(txt)
    return {
        "scheduled": has_trigger(txt, "schedule") and bool(crons),
        "crons": [{"expr": c, "hours": cron_hours(c), "hourly": is_hourly(c)}
                  for c in crons],
        "push": has_trigger(txt, "push"),
        "pull_request": has_trigger(txt, "pull_request"),
        "groups": groups,
        "run_id_group": any(bad_group(g) for g in groups),
        "working_concurrency": any(not bad_group(g) for g in groups),
        "sha_gate": has_sha_gate(txt),
    }


def summarize(results):
    """results: iterable of audit() dicts for scheduled workflows."""
    hist = Counter()
    n = early = hourly = no_conc = 0
    for r in results:
        for c in r["crons"]:
            n += 1
            hist.update(c["hours"])
            if c["hourly"]:
                hourly += 1
            if any(2 <= h <= 8 for h in c["hours"]):
                early += 1
        if not r["working_concurrency"]:
            no_conc += 1
    return {"crons": n, "hist": dict(sorted(hist.items())),
            "fire_02_08": early, "hourly": hourly,
            "workflows_without_working_concurrency": no_conc}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos", default=DEFAULT_REPOS)
    a = ap.parse_args()
    found = []
    for repo in a.repos.split(","):
        names = [n for n in gh_lines(f"repos/tuna-os/{repo}/contents/.github/workflows")
                 if n.endswith((".yml", ".yaml"))]
        for n in names:
            txt = fetch(repo, n)
            if not txt:
                print(f"{repo}/{n}: fetch failed")
                continue
            r = audit(txt)
            if not r["scheduled"]:
                continue
            found.append(r)
            print(f"\n{repo}/{n}")
            for c in r["crons"]:
                print(f"  cron '{c['expr']}' UTC hours={c['hours']}"
                      + (" HOURLY" if c["hourly"] else ""))
            print(f"  also push={r['push']} pull_request={r['pull_request']}")
            print(f"  concurrency={r['groups'] or 'NONE'}"
                  + ("  RUN_ID GROUP (never limits)" if r["run_id_group"] else ""))
            print(f"  sha-skip gate={r['sha_gate']}")
    s = summarize(found)
    print("\n== org summary")
    print(f"scheduled workflows: {len(found)}; crons: {s['crons']}")
    print(f"firing 02-08 UTC: {s['fire_02_08']}; hourly: {s['hourly']}")
    print(f"workflows without working concurrency group: "
          f"{s['workflows_without_working_concurrency']}")
    print(f"without sha gate: {sum(not r['sha_gate'] for r in found)}")
    print("fires by UTC hour:")
    for h in range(24):
        v = s["hist"].get(h, 0)
        print(f"  {h:02d} {v:4d} {'#' * min(v, 60)}")


if __name__ == "__main__":
    main()
