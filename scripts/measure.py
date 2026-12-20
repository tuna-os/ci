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

Phantom filter (2026-12-17): the 9 Dec-7 phantom runs (zero jobs,
never started, force-cancel returns HTTP 409 "cannot cancel a
workflow run that has not yet queued") must not pollute queue
stats with a permanent noise floor. Completed-only sampling
already excludes them; additionally, any job whose wait exceeds
--phantom-hours (default 24) is counted separately as
phantom_excluded and kept out of wait percentiles, since a >24h
wait in this org is a stuck/phantom artifact, not queue signal
(12-19h image-build baseline stays included).
"""
import argparse, json, statistics, subprocess, sys
from datetime import datetime, timedelta, timezone

READ_ERRORS = []  # paths gh could not read (partial results)

def gh(path):
    r = subprocess.run(["gh", "api", "--paginate", path],
                       capture_output=True, text=True)
    if r.returncode:
        print(f"gh api {path}: {r.stderr.strip()}", file=sys.stderr)
        READ_ERRORS.append(path)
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

def runner_minutes(jobs):
    """{repo: {workflow: {day: minutes}}} from job records (day = start date, UTC)."""
    out = {}
    for j in jobs:
        s, e = parse(j["started_at"]), parse(j["completed_at"])
        day = s.astimezone(timezone.utc).date().isoformat()
        d = out.setdefault(j["repo"], {}).setdefault(j["workflow"], {})
        d[day] = round(d.get(day, 0) + (e - s).total_seconds() / 60, 1)
    return out

def concurrency_series(jobs, interval_min=60, cap=180):
    """Active-job concurrency per interval: peak, time-weighted mean, headroom vs cap.

    Intervals are aligned to interval_min since the epoch; jobs are half-open
    [start, end) so back-to-back jobs do not overlap. Empty intervals between
    the first and last job are included with zeros.
    """
    iv = timedelta(minutes=interval_min)
    ev = []
    for j in jobs:
        s, e = parse(j["started_at"]), parse(j["completed_at"])
        if e > s:
            ev += [(s, 1), (e, -1)]
    if not ev:
        return []
    ev.sort(key=lambda x: (x[0], x[1]))  # ends (-1) before starts at same instant
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    def floor(t):
        return epoch + ((t - epoch) // iv) * iv
    t0, t1 = floor(ev[0][0]), ev[-1][0]
    series, level, i, b = [], 0, 0, t0
    while b < t1:
        be = b + iv
        while i < len(ev) and ev[i][0] <= b:  # events at the boundary belong here
            level += ev[i][1]
            i += 1
        peak, area, cur = level, 0.0, b
        while i < len(ev) and ev[i][0] < be:
            t, d = ev[i]
            area += level * (t - cur).total_seconds()
            cur = t
            level += d
            peak = max(peak, level)
            i += 1
        area += level * (be - cur).total_seconds()
        series.append({"start": b.isoformat(), "peak": peak,
                       "mean": round(area / iv.total_seconds(), 2),
                       "headroom": cap - peak, "over_cap": peak > cap})
        b = be
    return series

def markdown(summary):
    """Short markdown report: wait and runner-minutes by repo/workflow, peak vs cap."""
    def mm(d, keys):
        return " / ".join(str((d or {}).get(k)) for k in keys)
    lines = [f"## CI measurement ({summary.get('window_days')} days)", "",
             "| repo | runs sampled | jobs | phantom excluded | wait p50/p90/max (min) "
             "| exec p50/p90 (min) | exec total (runner-min) |",
             "|---|---|---|---|---|---|---|"]
    for repo, r in summary.get("repos", {}).items():
        lines.append(f"| {repo} | {r.get('runs_sampled', 0)} | {r.get('jobs', 0)} "
                     f"| {r.get('phantom_excluded', 0)} "
                     f"| {mm(r.get('queue_wait_min'), ('p50', 'p90', 'max'))} "
                     f"| {mm(r.get('exec_min'), ('p50', 'p90'))} "
                     f"| {(r.get('exec_min') or {}).get('total', 0)} |")
    lines += ["", "| repo | workflow | jobs | wait p50 (min) | wait p90 (min) | runner-min |",
             "|---|---|---|---|---|---|"]
    for repo, r in summary.get("repos", {}).items():
        waits = r.get("workflow_wait_min", {})
        rm = r.get("runner_minutes", {})
        for wf in sorted(set(waits) | set(rm)):
            w = waits.get(wf, {})
            tot = round(sum(rm.get(wf, {}).values()))
            lines.append(f"| {repo} | {wf} | {w.get('jobs', 0)} | {w.get('p50')} "
                         f"| {w.get('p90')} | {tot} |")
    c = summary.get("concurrency", {})
    lines += ["", f"Peak concurrency: **{c.get('peak', 0)}** of cap {c.get('cap')} "
              f"({c.get('intervals_over_cap', 0)} intervals over cap). "
              "Sampled jobs only: a lower bound."]
    return "\n".join(lines) + "\n"

def append_jsonl(path, summary):
    """Append one compact line per run (append mode only, never truncates)."""
    c = summary.get("concurrency", {})
    rec = {"generated_at": summary.get("generated_at"),
           "window_days": summary.get("window_days"),
           "repos": {k: {f: v[f] for f in v if f not in ("runner_minutes", "workflow_wait_min")}
                     for k, v in summary.get("repos", {}).items()},
           "concurrency": {k: c.get(k) for k in ("peak", "cap", "intervals_over_cap")},
           "partial": bool(summary.get("partial")),
           "read_errors": len(summary.get("read_errors", []))}
    with open(path, "a") as f:
        f.write(json.dumps(rec, separators=(",", ":")) + "\n")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--org", default="tuna-os")
    ap.add_argument("--repos", default="tunaOS,tuna-desktop,tunaos-packages,tuna-mail,escape-hatch,spindle,gtk-office-suite,ci")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--out", default=None)
    ap.add_argument("--markdown", default=None,
                    help="also write a markdown report to this path")
    ap.add_argument("--jsonl", default=None,
                    help="append one compact JSON line for this run to this path")
    ap.add_argument("--interval-min", type=int, default=60,
                    help="concurrency series bucket size")
    ap.add_argument("--cap", type=int, default=180,
                    help="org concurrent-job limit to compare against")
    ap.add_argument("--phantom-hours", type=float, default=24,
                    help="exclude waits above this from percentiles (phantom noise)")
    a = ap.parse_args()
    since = datetime.now(timezone.utc) - timedelta(days=a.days-1)
    summary = {"generated_at": datetime.now(timezone.utc).isoformat(),
               "org": a.org, "window_days": a.days, "note": "job fan-out capped 40 runs/day/repo; wait=started-created, exec=completed-started, minutes", "repos": {}}
    alljobs = []
    for repo in a.repos.split(","):
        waits, execs, njobs, nruns, phantom = [], [], 0, 0, 0
        rjobs = []
        wf_waits = {}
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
                            wait_min = (s - c).total_seconds() / 60
                            if wait_min > a.phantom_hours * 60:
                                phantom += 1
                                continue
                            waits.append(wait_min)
                            wf_waits.setdefault(run.get("name") or "?", []).append(wait_min)
                            execs.append((e - s).total_seconds() / 60)
                            njobs += 1
                            rjobs.append({"repo": repo, "workflow": run.get("name") or "?",
                                          "started_at": job["started_at"],
                                          "completed_at": job["completed_at"]})
        summary["repos"][repo] = {
            "runs_sampled": nruns, "jobs": njobs, "phantom_excluded": phantom,
            "queue_wait_min": {"p50": pct(waits, 50), "p90": pct(waits, 90),
                               "max": round(max(waits), 1) if waits else None},
            "exec_min": {"p50": pct(execs, 50), "p90": pct(execs, 90),
                         "total": round(sum(execs))},
            "runner_minutes": runner_minutes(rjobs).get(repo, {}),
            "workflow_wait_min": {w: {"jobs": len(v), "p50": pct(v, 50), "p90": pct(v, 90)}
                                  for w, v in sorted(wf_waits.items())},
        }
        alljobs += rjobs
        print(repo, summary["repos"][repo], file=sys.stderr)
    series = concurrency_series(alljobs, a.interval_min, a.cap)
    summary["concurrency"] = {
        "cap": a.cap, "interval_min": a.interval_min,
        "peak": max((x["peak"] for x in series), default=0),
        "intervals_over_cap": sum(x["over_cap"] for x in series),
        "note": "sampled jobs only (40 runs/day/repo cap): a lower bound",
        "series": series}
    summary["partial"] = bool(READ_ERRORS)
    summary["read_errors"] = list(READ_ERRORS)
    text = json.dumps(summary, indent=2)
    if a.out:
        open(a.out, "w").write(text + "\n")
    if a.markdown:
        open(a.markdown, "w").write(markdown(summary))
    if a.jsonl:
        append_jsonl(a.jsonl, summary)
    print(text)
    if READ_ERRORS:
        print(f"measure: {len(READ_ERRORS)} reads failed; results are partial",
              file=sys.stderr)
        return 2
    return 0

if __name__ == "__main__":
    sys.exit(main())
