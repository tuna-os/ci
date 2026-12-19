#!/usr/bin/env python3
"""Larger-runner trial comparison (issue #9).

Read-only. Per arm: median job wall time, median queue-to-assign
(started_at - created_at) and estimated pool cost (each job's wall
time rounded up to whole minutes x --rate). Prints markdown rows
for docs/measurement.md (disk headroom is filled in by hand from the
`df -h` step). Never edits any repo.

Usage:
  scripts/runner-trial-compare.py --repo tuna-os/tunaOS \
      --arm standard=111,112,113 --arm tuna-8core=121,122,123 \
      --rate standard=0 --rate tuna-8core=0.022 [--job SUBSTRING]
  scripts/runner-trial-compare.py --dir DIR --rate tuna-8core=0.022
      (offline, no gh: DIR/<arm>/*.json, each file the output of
       `gh api repos/{o}/{r}/actions/runs/{id}/jobs`)
Requires `gh` authenticated (read-only) only for --arm.
"""
import argparse, json, math, pathlib, statistics, subprocess, sys
from datetime import datetime


def ts(v):
    return datetime.fromisoformat(v.replace("Z", "+00:00"))


def job_stats(payload, name_filter=""):
    """[(wall_s, queue_s)] for completed jobs in one jobs payload."""
    out = []
    for j in payload.get("jobs", []):
        if name_filter and name_filter not in (j.get("name") or ""):
            continue
        s, c, e = j.get("started_at"), j.get("created_at"), j.get("completed_at")
        if not (s and c and e) or j.get("conclusion") == "skipped":
            continue
        out.append(((ts(e) - ts(s)).total_seconds(),
                    max(0.0, (ts(s) - ts(c)).total_seconds())))
    return out


def summarize(stats, rate):
    if not stats:
        return None
    walls = [w for w, _ in stats]
    queues = [q for _, q in stats]
    minutes = sum(math.ceil(w / 60) for w in walls)
    return {"jobs": len(stats), "wall": statistics.median(walls),
            "queue": statistics.median(queues),
            "minutes": minutes, "cost": minutes * rate}


def fmt(s):
    s = int(round(s))
    return f"{s // 60}m{s % 60:02d}s"


def gh_jobs(repo, run_id):
    r = subprocess.run(["gh", "api", "--paginate",
                        f"repos/{repo}/actions/runs/{run_id}/jobs"],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"gh api failed for run {run_id}: {r.stderr.strip()}")
    return parse_pages(r.stdout)


def parse_pages(raw):
    """`gh api --paginate` prints one JSON object per page, back to
    back; merge their `jobs` lists into one payload."""
    dec, i, jobs = json.JSONDecoder(), 0, []
    raw = raw.strip()
    while i < len(raw):
        obj, i = dec.raw_decode(raw, i)
        jobs.extend(obj.get("jobs", []))
        while i < len(raw) and raw[i].isspace():
            i += 1
    return {"jobs": jobs}


def load_dir(d):
    arms = {}
    for sub in sorted(p for p in pathlib.Path(d).iterdir() if p.is_dir()):
        arms[sub.name] = [json.loads(f.read_text()) for f in sorted(sub.glob("*.json"))]
    return arms


def render(arms, rates, name_filter=""):
    lines = ["| arm | runs | jobs | median wall | median queue-to-assign | disk headroom (`df -h`) | job-minutes | est. pool cost |",
             "|---|---|---|---|---|---|---|---|"]
    for arm, payloads in arms.items():
        stats = [x for p in payloads for x in job_stats(p, name_filter)]
        s = summarize(stats, rates.get(arm, 0.0))
        if s is None:
            lines.append(f"| {arm} | {len(payloads)} | 0 | n/a | n/a | pending | 0 | $0.00 |")
        else:
            lines.append(f"| {arm} | {len(payloads)} | {s['jobs']} | {fmt(s['wall'])} | "
                         f"{fmt(s['queue'])} | pending | {s['minutes']} | ${s['cost']:.2f} |")
    return "\n".join(lines)


def kv(items, conv):
    out = {}
    for it in items or []:
        k, _, v = it.partition("=")
        if not v:
            sys.exit(f"expected NAME=VALUE, got {it!r}")
        out[k] = conv(v)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", default="tuna-os/tunaOS")
    ap.add_argument("--arm", action="append", metavar="NAME=RUN_ID[,RUN_ID...]")
    ap.add_argument("--dir", help="offline: DIR/<arm>/*.json jobs payloads")
    ap.add_argument("--rate", action="append", metavar="NAME=USD",
                    help="USD per job-minute for an arm (default 0)")
    ap.add_argument("--job", default="", help="only jobs whose name contains this")
    a = ap.parse_args(argv)
    if bool(a.arm) == bool(a.dir):
        ap.error("give exactly one of --arm or --dir")
    rates = kv(a.rate, float)
    if a.dir:
        arms = load_dir(a.dir)
    else:
        arms = {k: [gh_jobs(a.repo, r) for r in v.split(",") if r]
                for k, v in kv(a.arm, str).items()}
    print(render(arms, rates, a.job))


if __name__ == "__main__":
    main()
