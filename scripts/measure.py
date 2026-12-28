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
import argparse, json, statistics, subprocess, sys, time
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

def run_is_fork(run):
    """True when the run's head repo differs from its repo; None when unknown."""
    head = (run.get("head_repository") or {}).get("full_name")
    base = (run.get("repository") or {}).get("full_name")
    if not head or not base:
        return None
    return head != base

def job_breakdowns(jobs):
    """Wait stats by label set, fork flag and runner group, plus conclusion counts.

    jobs: per-job records (created_at/started_at/completed_at; labels, fork,
    runner_group, conclusion optional, so older records still work).
    """
    def stats(groups):
        return {k: {"jobs": len(v), "p50": pct(v, 50), "p90": pct(v, 90)}
                for k, v in sorted(groups.items())}
    labels, forks, groups, concl = {}, {}, {}, {}
    for j in jobs:
        w = (parse(j["started_at"]) - parse(j["created_at"])).total_seconds() / 60
        labels.setdefault(",".join(sorted(j.get("labels") or [])) or "(none)", []).append(w)
        fk = j.get("fork")
        forks.setdefault("unknown" if fk is None else "fork" if fk else "internal",
                         []).append(w)
        groups.setdefault(j.get("runner_group") or "(none)", []).append(w)
        c = j.get("conclusion") or "(none)"
        concl[c] = concl.get(c, 0) + 1
    return {"label_wait_min": stats(labels), "fork_wait_min": stats(forks),
            "runner_group_wait_min": stats(groups),
            "conclusion_counts": dict(sorted(concl.items()))}

def window_days(since=None, until=None, days=7, now=None):
    """UTC dates (YYYY-MM-DD) to sample. since/until are inclusive and override days."""
    now = now or datetime.now(timezone.utc)
    if since or until:
        end = (datetime.strptime(until, "%Y-%m-%d").date() if until
               else now.date())
        start = (datetime.strptime(since, "%Y-%m-%d").date() if since
                 else end - timedelta(days=days - 1))
        if start > end:
            raise ValueError(f"--since {start} is after --until {end}")
        return [(start + timedelta(days=i)).isoformat()
                for i in range((end - start).days + 1)]
    first = now - timedelta(days=days - 1)
    return [(first + timedelta(days=i)).date().isoformat() for i in range(days)]

def filter_runs(runs, workflow_path=None, event=None):
    """Keep runs whose `path` equals workflow_path and `event` equals event.

    A filter left as None is not applied, so with neither set the list is
    returned unchanged.
    """
    return [r for r in runs
            if (not workflow_path or r.get("path") == workflow_path)
            and (not event or r.get("event") == event)]

def run_record(run, jobs):
    """Per-run record from a run and its API jobs.

    Counts only jobs that ran (start and end stamped, not skipped).
    runner_min = sum(completed - started); wall_min = first job start to
    last job end (None when no job ran).
    """
    ran = []
    for job in jobs:
        s, e = parse(job.get("started_at")), parse(job.get("completed_at"))
        if s and e and e >= s and job.get("conclusion") != "skipped":
            ran.append({"created_at": job.get("created_at"),
                        "started_at": job["started_at"],
                        "completed_at": job["completed_at"]})
    starts = [parse(x["started_at"]) for x in ran]
    ends = [parse(x["completed_at"]) for x in ran]
    return {"id": run.get("id"), "created_at": run.get("created_at"),
            "conclusion": run.get("conclusion"), "jobs": len(ran),
            "runner_min": round(sum((e - s).total_seconds() / 60
                                    for s, e in zip(starts, ends)), 1),
            "wall_min": (round((max(ends) - min(starts)).total_seconds() / 60, 1)
                         if ran else None)}, ran

def filtered_block(listed, records, jobs, ndays, interval_min=60, cap=180):
    """summary['runs_filtered'] for one repo.

    listed: every run that matched the filter (from the run list, before the fan-out cap); records/jobs: run_record() results for the runs that were
    fanned out to the jobs API; ndays: UTC days in the window.

    Run counts (runs, runs_per_day, runs_by_day) and the failure rate come
    from `listed`, so the fan-out cap and the time budget do not change them.
    Job-derived figures (jobs/run, runner-min/day, wall, peak) cover only the
    sampled runs; `complete` is false when some listed runs were not sampled
    and then runner_min_per_day is a lower bound.
    """
    by_day = {}
    for r in listed:
        day = (r.get("created_at") or "?")[:10]
        by_day[day] = by_day.get(day, 0) + 1
    walls = [r["wall_min"] for r in records if r["wall_min"] is not None]
    done = [r for r in listed if r.get("conclusion")]
    failed = sum(1 for r in done if r["conclusion"] == "failure")
    series = concurrency_series(jobs, interval_min, cap)
    n = max(ndays, 1)
    return {"runs": len(listed), "runs_sampled": len(records),
            "complete": len(records) == len(listed), "window_days": ndays,
            "runs_per_day": round(len(listed) / n, 2),
            "runs_by_day": dict(sorted(by_day.items())),
            "jobs_per_run": {"p50": pct([r["jobs"] for r in records], 50),
                             "p90": pct([r["jobs"] for r in records], 90)},
            "runner_min_per_day": round(sum(r["runner_min"] for r in records) / n, 1),
            "wall_min": {"p50": pct(walls, 50), "max": max(walls) if walls else None},
            "completed_runs": len(done), "failed_runs": failed,
            "failure_rate": round(failed / len(done), 3) if done else None,
            "peak_concurrent_jobs": max((x["peak"] for x in series), default=0),
            "records": records}

def fanout_runs(runs, max_runs):
    """Split runs into (fanned_out, skipped) under the per-day cap (0 = no cap)."""
    if max_runs and max_runs > 0:
        return runs[:max_runs], runs[max_runs:]
    return runs, []

def concurrency_series(jobs, interval_min=60, cap=180):
    """Active-job concurrency per interval: peak, time-weighted mean, headroom vs cap.

    Also `queued`: jobs waiting in the bucket (created_at <= bucket end and
    started_at > bucket start; needs created_at on the job record), and
    the buckets run from the earliest created_at when present.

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
    waits = [(parse(j["created_at"]), parse(j["started_at"])) for j in jobs
             if j.get("created_at") and j.get("started_at")]
    t0, t1 = floor(min([ev[0][0]] + [c for c, _ in waits])), ev[-1][0]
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
        queued = sum(1 for c, st in waits if c <= be and st > b)
        series.append({"start": b.isoformat(), "peak": peak, "queued": queued,
                       "mean": round(area / iv.total_seconds(), 2),
                       "headroom": cap - peak, "over_cap": peak > cap})
        b = be
    return series

RUN_CAP = 1000  # GitHub returns at most 1,000 results per runs-list query


def list_day_runs(gh_fn, org, repo, day, cap=RUN_CAP):
    """Completed runs created on `day`; split by hour when the day hits the cap.

    Returns (runs, truncated) where truncated lists the days/hours that
    still returned `cap` results, so a capped sample is never complete.
    """
    def query(created):
        runs = []
        for page in gh_fn(f"repos/{org}/{repo}/actions/runs"
                          f"?status=completed&created={created}&per_page=100"):
            runs += page.get("workflow_runs", [])
        return runs
    runs = query(day)
    if len(runs) < cap:
        return runs, []
    seen, merged, truncated = set(), [], []
    for h in range(24):
        hour = f"{day}T{h:02d}:00:00Z..{day}T{h:02d}:59:59Z"
        hruns = query(hour)
        if len(hruns) >= cap:
            truncated.append(f"{day}T{h:02d}")
        for r in hruns:
            if r["id"] not in seen:
                seen.add(r["id"])
                merged.append(r)
    return merged, truncated


def markdown(summary):
    """Short markdown report: wait and runner-minutes by repo/workflow, peak vs cap."""
    def mm(d, keys):
        return " / ".join(str((d or {}).get(k)) for k in keys)
    reason = summary.get("partial_reason")
    if not reason and summary.get("read_errors"):
        reason = "read errors"
    lines = [f"Partial: **{'yes' if summary.get('partial') else 'no'}** "
             f"(reason: {reason or 'none'})", "",
             f"## CI measurement ({summary.get('window_days')} days)", "",
             "| repo | runs sampled | jobs | phantom excluded | wait p50/p90/max (min) "
             "| exec p50/p90 (min) | exec total (runner-min) | truncated days |",
             "|---|---|---|---|---|---|---|---|"]
    for repo, r in summary.get("repos", {}).items():
        lines.append(f"| {repo} | {r.get('runs_sampled', 0)} | {r.get('jobs', 0)} "
                     f"| {r.get('phantom_excluded', 0)} "
                     f"| {mm(r.get('queue_wait_min'), ('p50', 'p90', 'max'))} "
                     f"| {mm(r.get('exec_min'), ('p50', 'p90'))} "
                     f"| {(r.get('exec_min') or {}).get('total', 0)} "
                     f"| {', '.join(r.get('truncated_days', [])) or '-'} |")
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
    lines += ["", "| repo | labels | jobs | wait p50 (min) | wait p90 (min) |",
              "|---|---|---:|---:|---:|"]
    for repo, r in summary.get("repos", {}).items():
        top = sorted(r.get("label_wait_min", {}).items(),
                     key=lambda kv: (-kv[1].get("jobs", 0), kv[0]))[:5]
        for label, w in top:
            lines.append(f"| {repo} | {label} | {w.get('jobs', 0)} | "
                         f"{w.get('p50')} | {w.get('p90')} |")
    lines += ["", "| repo | event | jobs | wait p50 (min) | wait p90 (min) |",
              "|---|---|---:|---:|---:|"]
    for repo, r in summary.get("repos", {}).items():
        for event, w in sorted(r.get("event_wait_min", {}).items()):
            lines.append(f"| {repo} | {event} | {w.get('jobs', 0)} | "
                         f"{w.get('p50')} | {w.get('p90')} |")
    filtered = {repo: r["runs_filtered"] for repo, r in summary.get("repos", {}).items()
                if r.get("runs_filtered")}
    if filtered:
        f = summary.get("filters", {})
        lines += ["", f"### Filtered runs (workflow path: {f.get('workflow_path') or 'any'}, "
                  f"event: {f.get('event') or 'any'})", "",
                  "| repo | runs listed | runs sampled | runs/day | jobs/run p50/p90 "
                  "| runner-min/day | wall p50/max (min) | failure rate "
                  "| peak concurrent jobs |",
                  "|---|---:|---:|---:|---|---:|---|---:|---:|"]
        for repo, b in filtered.items():
            lines.append(f"| {repo} | {b['runs']} | {b['runs_sampled']} "
                         f"| {b['runs_per_day']} "
                         f"| {mm(b['jobs_per_run'], ('p50', 'p90'))} "
                         f"| {b['runner_min_per_day']} "
                         f"| {mm(b['wall_min'], ('p50', 'max'))} "
                         f"| {b['failure_rate']} ({b['failed_runs']}/{b['completed_runs']}) "
                         f"| {b['peak_concurrent_jobs']} |")
        for repo, b in filtered.items():
            if not b["complete"]:
                lines.append(f"\n**{repo}: only {b['runs_sampled']} of {b['runs']} "
                             "listed runs were fanned out to jobs (fan-out cap or time "
                             "budget).** runs/day and failure rate use all listed runs; "
                             "jobs/run, runner-min/day, wall and peak cover the sampled "
                             "runs only (lower bounds). Use `max_runs_per_day=0`.")
    c = summary.get("concurrency", {})
    lines += ["", f"Peak concurrency: **{c.get('peak', 0)}** of cap {c.get('cap')} "
              f"({c.get('intervals_over_cap', 0)} intervals over cap). "
              f"Peak queued: **{c.get('peak_queued', 0)}** jobs in one interval. "
              "Sampled jobs only: a lower bound."]
    ce = summary.get("concurrency_by_event", {}).get("pull_request", {})
    lines.append(f"pull_request-only concurrency peak: **{ce.get('peak', 0)}**; "
                 f"peak_queued: **{ce.get('peak_queued', 0)}**.")
    return "\n".join(lines) + "\n"

JSONL_SKIP = ("runner_minutes", "workflow_wait_min", "label_wait_min",
              "fork_wait_min", "runner_group_wait_min", "conclusion_counts")

def append_jsonl(path, summary):
    """Append one compact line per run (append mode only, never truncates)."""
    c = summary.get("concurrency", {})
    rec = {"generated_at": summary.get("generated_at"),
           "window_days": summary.get("window_days"),
           "repos": {k: {f: v[f] for f in v if f not in JSONL_SKIP}
                     for k, v in summary.get("repos", {}).items()},
           "concurrency": {k: c.get(k) for k in
                           ("peak", "cap", "intervals_over_cap", "peak_queued")},
           "concurrency_by_event": summary.get("concurrency_by_event", {}),
           "partial": bool(summary.get("partial")),
           "read_errors": len(summary.get("read_errors", []))}
    with open(path, "a") as f:
        f.write(json.dumps(rec, separators=(",", ":")) + "\n")

def budget_spent(start, budget_min, now=None):
    """True when the monotonic time budget (minutes) is used up; 0 = unlimited."""
    if not budget_min or budget_min <= 0:
        return False
    now = time.monotonic() if now is None else now
    return (now - start) / 60 >= budget_min


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--org", default="tuna-os")
    ap.add_argument("--repos", default="tunaOS,tuna-desktop,tunaos-packages,tuna-mail,escape-hatch,spindle,gtk-office-suite,ci")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--since", default=None, metavar="YYYY-MM-DD",
                    help="first UTC date, inclusive (overrides --days)")
    ap.add_argument("--until", default=None, metavar="YYYY-MM-DD",
                    help="last UTC date, inclusive (default today when --since set)")
    ap.add_argument("--max-runs-per-day", type=int, default=40,
                    help="job fan-out cap per repo per day; 0 = no cap")
    ap.add_argument("--workflow-path", default=None, metavar="PATH",
                    help="only runs whose path equals PATH, e.g. "
                         ".github/workflows/v2-tests.yml; adds runs_filtered")
    ap.add_argument("--event", default=None,
                    help="only runs of this event, e.g. schedule; adds runs_filtered")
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
    ap.add_argument("--budget-minutes", type=float, default=50,
                    help="stop job fan-out after this many minutes and report "
                         "partial (exit 2); 0 = no budget")
    a = ap.parse_args()
    t0 = time.monotonic()
    out_of_time = False
    try:
        days = window_days(a.since, a.until, a.days)
    except ValueError as err:
        ap.error(str(err))
    cap_txt = (f"{a.max_runs_per_day} runs/day/repo" if a.max_runs_per_day > 0
               else "no cap")
    window = f"{days[0]}..{days[-1]} UTC"
    summary = {"generated_at": datetime.now(timezone.utc).isoformat(),
               "org": a.org, "window_days": len(days), "window": window,
               "max_runs_per_day": a.max_runs_per_day,
               "note": f"window {window}; job fan-out cap: {cap_txt}; wait=started-created, exec=completed-started, minutes",
               "headline": {},
               "repos": {}}
    filtering = bool(a.workflow_path or a.event)
    if filtering:
        summary["filters"] = {"workflow_path": a.workflow_path, "event": a.event}
        summary["note"] += (f"; runs filtered to path={a.workflow_path or 'any'} "
                            f"event={a.event or 'any'}")
    alljobs = []
    for repo in a.repos.split(","):
        waits, execs, njobs, nruns, phantom = [], [], 0, 0, 0
        fanned, skipped = 0, 0
        rjobs = []
        wf_waits = {}
        event_waits = {}
        truncated_days = []
        frecords, fjobs, flisted = [], [], []
        # slice by day (hourly when capped) to stay under 1,000-run cap per query
        for day in days:
            runs, trunc = list_day_runs(gh, a.org, repo, day)
            truncated_days += trunc
            runs = filter_runs(runs, a.workflow_path, a.event)
            nruns += len(runs)
            if filtering:
                flisted += runs
            todo, skip = fanout_runs(runs, a.max_runs_per_day)
            skipped += len(skip)
            day_fanned = 0
            for i, run in enumerate(todo):  # cap job fan-out per day, noted in output
                if not out_of_time and budget_spent(t0, a.budget_minutes):
                    out_of_time = True
                if out_of_time:
                    skipped += len(todo) - i
                    break
                fanned += 1
                day_fanned += 1
                pages = gh(f"repos/{a.org}/{repo}/actions/runs/{run['id']}/jobs?per_page=100")
                run_jobs = [job for page in pages for job in page.get("jobs", [])]
                if filtering:
                    rec, ran = run_record(run, run_jobs)
                    frecords.append(rec)
                    fjobs += ran
                for job in run_jobs:
                    c, s, e = (parse(job.get("created_at")),
                               parse(job.get("started_at")),
                               parse(job.get("completed_at")))
                    if c and s and e and s >= c and e >= s:
                        wait_min = (s - c).total_seconds() / 60
                        if wait_min > a.phantom_hours * 60:
                            phantom += 1
                            continue
                        event = run.get("event") or "?"
                        waits.append(wait_min)
                        wf_waits.setdefault(run.get("name") or "?", []).append(wait_min)
                        event_waits.setdefault(event, []).append(wait_min)
                        execs.append((e - s).total_seconds() / 60)
                        njobs += 1
                        rjobs.append({"repo": repo, "workflow": run.get("name") or "?",
                                      "event": event,
                                      "labels": job.get("labels") or [],
                                      "conclusion": job.get("conclusion"),
                                      "runner_group": job.get("runner_group_name"),
                                      "fork": run_is_fork(run),
                                      "created_at": job["created_at"],
                                      "started_at": job["started_at"],
                                      "completed_at": job["completed_at"]})
            print(f"{repo} {day}: listed={len(runs)} fanned_out={day_fanned} "
                  f"elapsed={(time.monotonic() - t0) / 60:.1f}min", file=sys.stderr)
        summary["repos"][repo] = {
            "runs_sampled": nruns, "runs_fanned_out": fanned,
            "runs_skipped": skipped, "truncated_days": truncated_days,
            "jobs": njobs, "phantom_excluded": phantom,
            "queue_wait_min": {"p50": pct(waits, 50), "p90": pct(waits, 90),
                               "max": round(max(waits), 1) if waits else None},
            "exec_min": {"p50": pct(execs, 50), "p90": pct(execs, 90),
                         "total": round(sum(execs))},
            "runner_minutes": runner_minutes(rjobs).get(repo, {}),
            "workflow_wait_min": {w: {"jobs": len(v), "p50": pct(v, 50), "p90": pct(v, 90)}
                                  for w, v in sorted(wf_waits.items())},
            "event_wait_min": {event: {"jobs": len(v), "p50": pct(v, 50),
                                       "p90": pct(v, 90)}
                               for event, v in sorted(event_waits.items())},
            **job_breakdowns(rjobs),
        }
        if filtering:
            summary["repos"][repo]["runs_filtered"] = filtered_block(
                flisted, frecords, fjobs, len(days), a.interval_min, a.cap)
        alljobs += rjobs
        print(repo, summary["repos"][repo], file=sys.stderr)
    series = concurrency_series(alljobs, a.interval_min, a.cap)
    summary["concurrency"] = {
        "cap": a.cap, "interval_min": a.interval_min,
        "peak": max((x["peak"] for x in series), default=0),
        "intervals_over_cap": sum(x["over_cap"] for x in series),
        "peak_queued": max((x["queued"] for x in series), default=0),
        "note": f"sampled jobs only (fan-out cap: {cap_txt}): a lower bound",
        "series": series}
    pull_request_series = concurrency_series(
        [job for job in alljobs if job["event"] == "pull_request"],
        a.interval_min, a.cap)
    summary["concurrency_by_event"] = {
        "pull_request": {
            "peak": max((x["peak"] for x in pull_request_series), default=0),
            "peak_queued": max((x["queued"] for x in pull_request_series), default=0),
        }
    }
    summary["partial"] = bool(READ_ERRORS) or out_of_time
    if out_of_time:
        summary["partial_reason"] = "time budget"
    summary["read_errors"] = list(READ_ERRORS)
    summary["headline"] = {
        "partial": summary["partial"],
        "partial_reason": summary.get("partial_reason"),
        "read_errors_count": len(summary["read_errors"]),
        "read_errors": summary["read_errors"][:5],
        "concurrency": {
            "peak": summary["concurrency"]["peak"],
            "peak_queued": summary["concurrency"]["peak_queued"],
        },
        "concurrency_by_event": {
            "pull_request": summary["concurrency_by_event"]["pull_request"],
        },
        "repos": {
            repo: {
                "pull_request": {
                    key: stats.get(key)
                    for key in ("jobs", "p50", "p90")
                } if (stats := data.get("event_wait_min", {}).get("pull_request"))
                else {"jobs": 0, "p50": None, "p90": None}
            }
            for repo, data in summary["repos"].items()
        },
    }
    text = json.dumps(summary, indent=2)
    if a.out:
        open(a.out, "w").write(text + "\n")
    if a.markdown:
        open(a.markdown, "w").write(markdown(summary))
    if a.jsonl:
        append_jsonl(a.jsonl, summary)
    print(text)
    if out_of_time:
        print(f"measure: time budget of {a.budget_minutes} min spent; "
              "results are partial", file=sys.stderr)
    if READ_ERRORS:
        print(f"measure: {len(READ_ERRORS)} reads failed; results are partial",
              file=sys.stderr)
    if READ_ERRORS or out_of_time:
        return 2
    return 0

if __name__ == "__main__":
    sys.exit(main())
