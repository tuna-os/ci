#!/usr/bin/env python3
"""Per-job CI measurement collector (issue #1, phase 0).

Ports the measure/hive-velocity.py pattern: separate queue wait
(started_at - created_at) from execution (completed_at - started_at)
at JOB level (run-level run_started_at is stamped at creation and
hides queue wait). Slices by created date to page past the
1,000-run API cap per query.

Usage:
  scripts/measure.py --org tuna-os --repos tunaOS,tuna-desktop \
      --days 7 --out data/summaries/2026-12-17.json
  scripts/measure.py --org tuna-os --days 7   # top repos auto

Raw per-job JSONL is NOT committed (.gitignore); only the aggregated
summary JSON is. Requires `gh` authenticated (read-only API).
"""
import argparse, json, statistics, subprocess, sys
from datetime import datetime, timedelta, timezone

def gh(path):
    r = subprocess.run(["gh", "api", "--paginate", path],
                       capture_output=True, text=True)
    if r.returncode:
        print(f"gh api {path}: {r.stderr.strip()}", file=sys.stderr)
        return []
    # --paginate concatenates JSON objects; parse stream
    out, dec, i = [], json.JSONDecoder(), 0
    s = r.stdout.strip()
    while i < len(s):
        obj, j = dec.raw_decode(s, i)
        out.append(obj); i = j
        while i < len(s) and s[i].isspace(): i += 1
    return out

def parse(t):
    return datetime.fromisoformat(t.replace("Z", "+00:00")) if t else None

def pct(vals, p):
    if not vals: return None
    vals = sorted(vals)
    k = min(len(vals) - 1, int(round(p / 100 * (len(vals) - 1))))
    return round(vals[k], 1)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--org", default="tuna-os")
    ap.add_argument("--repos", default="tunaOS,tuna-desktop,tunaos-packages,tuna-mail,escape-hatch,spindle,gtk-office-suite,ci")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    since = datetime.now(timezone.utc) - timedelta(days=a.days-1)
    summary = {"generated_at": datetime.now(timezone.utc).isoformat(),
               "org": a.org, "window_days": a.days, "note": "job fan-out capped 40 runs/day/repo; wait=started-created, exec=completed-started, minutes", "repos": {}}
    for repo in a.repos.split(","):
        waits, execs, njobs, nruns = [], [], 0, 0
        # slice by day to stay under 1,000-run cap per query
        for d in range(a.days):
            day = (since + timedelta(days=d)).date().isoformat()
            runs = []
            for page in gh(f"repos/{a.org}/{repo}/actions/runs"
                           f"?status=completed&created={day}&per_page=100"):
                runs += page.get("workflow_runs", [])
            nruns += len(runs)
            for run in runs[:40]:  # cap job fan-out per day, noted in output
                for page in gh(f"repos/{a.org}/{repo}/actions/runs/{run['id']}/jobs?per_page=100"):
                    for job in page.get("jobs", []):
                        c, s, e = (parse(job.get("created_at")),
                                   parse(job.get("started_at")),
                                   parse(job.get("completed_at")))
                        if c and s and e and s >= c and e >= s:
                            waits.append((s - c).total_seconds() / 60)
                            execs.append((e - s).total_seconds() / 60)
                            njobs += 1
        summary["repos"][repo] = {
            "runs_sampled": nruns, "jobs": njobs,
            "queue_wait_min": {"p50": pct(waits, 50), "p90": pct(waits, 90),
                               "max": round(max(waits), 1) if waits else None},
            "exec_min": {"p50": pct(execs, 50), "p90": pct(execs, 90),
                         "total": round(sum(execs))},
        }
        print(repo, summary["repos"][repo], file=sys.stderr)
    text = json.dumps(summary, indent=2)
    if a.out:
        open(a.out, "w").write(text + "\n")
    print(text)

if __name__ == "__main__":
    main()
