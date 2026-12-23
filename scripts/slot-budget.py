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
Hosted jobs that never got a runner (skipped, or cancelled while queued:
runner_id present but null or 0) are excluded from the same figures and
from setup timing, and reported as org.excluded_no_runner. Their run is
still counted. Records with no runner_id key (older dumps) are counted.

Usage: scripts/slot-budget.py [--org tuna-os] [--repos a,b] [--days 7]
                              [--cap 180] [--json] [--max-runs-per-repo N]
                              [--budget-minutes N] [--workers N]
                              [--out-md FILE] [--out-json FILE]
                              [--dump-jobs FILE]
       scripts/slot-budget.py --jobs-file jobs.jsonl [--json]
One live invocation fetches once and can write all three outputs.
--dump-jobs appends each record to FILE as it is fetched (flushed per
repo) so a cut-short run still leaves data; re-read it with --jobs-file.
--workers N (default 4) fetches the jobs pages of up to N runs at once;
the output is the same for any N. Keep it low: API rate limits.
Fetch problems (including truncation by --max-runs-per-repo or by the
1,000-run API cap) are written to
the dump as {"error": "..."} lines and shown in the report as partial.
Progress goes to stderr.
Offline input: one JSON object per line with repo, workflow, run_id,
started_at, completed_at, optional labels (list), runner_group_name,
runner_id and conclusion.
A run with no hosted jobs may be given as a line with only repo,
workflow and run_id.
Exit 2 if any read failed (partial results are still printed).
Needs `gh` (read-only) for live mode. Stdlib only.
"""
import argparse, collections, datetime as dt, json, math, statistics, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

DEFAULT_REPOS = ("tuna-desktop,installer,tunaOS,tuna-mail,spindle,"
                 "escape-hatch,gtk-office-suite,tunaos-packages,Tavern")
HOSTED_GROUP = "GitHub Actions"
RETRY_DELAYS = (2, 5, 10)
# lower-cased `gh` stderr fragments retried with RETRY_DELAYS
TRANSIENT_ERRORS = ("http 5", "timeout", "timed out",
                    "stream error", "connection reset")
RATE_DELAYS = (10, 30, 60)  # rate-limit (403/429) backoff, <= ~60s
MAX_ANNOTATION_LENGTH = 5000
MAX_SETUP_ANNOTATIONS = 6
RUN_CAP = 1000  # GitHub returns at most 1,000 results per runs-list query


class FetchError(Exception):
    """A gh/API fetch failed; results would be incomplete."""


class BudgetExceeded(FetchError):
    """The fetch time budget expired."""


def ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def is_hosted(j):
    if "self-hosted" in (j.get("labels") or []):
        return False
    return (j.get("runner_group_name") or HOSTED_GROUP) == HOSTED_GROUP


def never_ran(j):
    """True when the record says no runner was assigned (runner_id null or 0).
    A record without the key (older dumps) is unknown, so not excluded."""
    return "runner_id" in j and j["runner_id"] in (None, 0)


def used_hosted_slot(j):
    return is_hosted(j) and not never_ran(j)


def has_interval(j):
    return bool(j.get("started_at") and j.get("completed_at"))


def minutes(j):
    return max(0.0, (ts(j["completed_at"]) - ts(j["started_at"])).total_seconds() / 60)


def job_timing(job):
    """Per-job time from runner start to first workflow step and its fraction."""
    started, completed = job.get("started_at"), job.get("completed_at")
    duration = max(0.0, (ts(completed) - ts(started)).total_seconds() / 60) \
        if started and completed else None
    real_steps = [step for step in (job.get("steps") or [])
                  if step.get("name") and step.get("started_at")
                  and step["name"] not in ("Set up job", "Complete job")
                  and not step["name"].startswith("Post ")]
    first = min(real_steps, key=lambda step: ts(step["started_at"])) if real_steps else None
    first_started = first.get("started_at") if first else None
    elapsed = None
    if started and first_started:
        delta = (ts(first_started) - ts(started)).total_seconds() / 60
        if delta >= 0 and (duration is None or delta <= duration):
            elapsed = round(delta, 1)
        else:
            first_started = None
            first = None
    return {
        "first_real_step": first.get("name") if first else None,
        "first_real_step_started_at": first_started,
        "time_to_first_step_min": elapsed,
        "duration_min": round(duration, 1) if duration is not None else None,
        "setup_fraction": round(elapsed / duration, 3)
        if elapsed is not None and duration and duration > 0 else None,
    }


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
        if has_interval(j) and used_hosted_slot(j):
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


def parse_budget_minutes(value):
    minutes = float(value)
    if not math.isfinite(minutes) or minutes < 0:
        raise argparse.ArgumentTypeError(
            "must be a finite number >= 0 (0 = unlimited)")
    return minutes


def parse_workers(value):
    try:
        workers = int(value)
    except ValueError:
        workers = 0
    if workers < 1:
        raise argparse.ArgumentTypeError("must be an integer >= 1")
    return workers


def budget_spent(start, budget_min, now=None):
    """True when the monotonic time budget is used up; 0 = unlimited."""
    if budget_min <= 0:
        return False
    now = time.monotonic() if now is None else now
    return (now - start) / 60 >= budget_min


def remaining_budget(start, budget_min):
    if start is None or budget_min <= 0:
        return None
    return budget_min * 60 - (time.monotonic() - start)


def check_budget(start, budget_min):
    remaining = remaining_budget(start, budget_min)
    if remaining is not None and remaining <= 0:
        raise BudgetExceeded


def budget_error(errors, budget_min):
    reason = f"time budget of {budget_min:g} min spent; results partial"
    if reason not in errors:
        errors.append(reason)
    return reason


def aggregate(jobs, cap=180):
    """jobs: iterable of job dicts (see module doc)."""
    jobs = list(jobs)
    runs = collections.defaultdict(lambda: {"jobs": 0, "min": 0.0})
    setup = collections.defaultdict(list)
    for j in jobs:
        r = runs[(j["repo"], j.get("workflow", "?"), j["run_id"])]
        if has_interval(j) and used_hosted_slot(j):
            r["jobs"] += 1
            r["min"] += minutes(j)
        if used_hosted_slot(j) and j.get("time_to_first_step_min") is not None:
            setup[(j["repo"], j.get("workflow", "?"))].append(j)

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
    out["setup_timing"] = {}
    for (repo, wf), group in sorted(setup.items()):
        delays = [j["time_to_first_step_min"] for j in group]
        durations = [j["duration_min"] for j in group if j.get("duration_min") is not None]
        fractions = [j["setup_fraction"] for j in group
                     if j.get("setup_fraction") is not None]
        out["setup_timing"][f"{repo}/{wf}"] = {
            "jobs": len(group),
            "time_to_first_step_p50_min": statistics.median(delays),
            "job_duration_p50_min": statistics.median(durations) if durations else None,
            "setup_fraction_p50": statistics.median(fractions) if fractions else None,
        }
    peak, peak_t, p95 = sweep(jobs)
    left, left_pct = headroom(peak, cap)
    p95_left, _ = headroom(p95, cap)
    out["org"] = {"cap": cap, "peak": peak,
                  "peak_at": peak_t.isoformat() if peak_t else None,
                  "p95": p95, "headroom": left,
                  "headroom_pct": round(left_pct, 1), "p95_headroom": p95_left,
                  "excluded_no_runner": sum(is_hosted(j) and never_ran(j) for j in jobs),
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
    note = []
    partial_reason = a.get("partial_reason")
    if partial_reason:
        note = ["**PARTIAL RESULTS:**\n\n**Partial reason:** " + partial_reason]
        other_errors = [e for e in a.get("errors", []) if e != partial_reason]
        if other_errors:
            note[0] += "\n\n" + "\n".join(f"- {e}" for e in other_errors)
    elif a.get("errors"):
        note = ["**PARTIAL RESULTS:**\n\n" + "\n".join(f"- {e}" for e in a["errors"])]
    sections = [
        "### Org-wide hosted concurrency\n\n"
        f"- cap: {o['cap']}\n- peak concurrent hosted jobs: {o['peak']} "
        f"(at {o['peak_at']})\n- p95 concurrency (time-weighted): {o['p95']}\n"
        f"- headroom at peak: {o['headroom']} slots ({o['headroom_pct']}%)\n"
        f"- headroom at p95: {o['p95_headroom']} slots\n"
        f"- jobs excluded (no runner assigned): {or_na(o, 'excluded_no_runner')}",
        table("Per repo", a["repos"]), table("Per workflow", a["workflows"])]
    if a.get("setup_timing"):
        rows = ["### Setup timing by workflow", "",
                "| workflow | jobs | time to first step p50 (min) | job duration p50 (min) | setup fraction p50 |",
                "|---|---|---|---|---|"]
        for workflow, values in a["setup_timing"].items():
            rows.append(f"| {workflow} | {values['jobs']} "
                        f"| {values['time_to_first_step_p50_min']} "
                        f"| {values['job_duration_p50_min']} "
                        f"| {values['setup_fraction_p50']} |")
        sections.append("\n".join(rows))
    return "\n\n".join(note + sections)


def annotation(title, message):
    encoded = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::notice title={title}::{encoded}"


def or_na(mapping, key):
    """Value for key, or 'n/a' (never 0) when it is missing or None."""
    value = mapping.get(key)
    return "n/a" if value is None else value


def render_annotations(report, run_date=None):
    """Render compact check-run notices, reserving room for status."""
    repos = ["repo | runs | jobs/run median | jobs/run p90 | hosted runner-min"]
    for repo, values in sorted(report.get("repos", {}).items()):
        repos.append(f"{repo} | {values['runs']} "
                     f"| {values['jobs_per_run_median']} "
                     f"| {values['jobs_per_run_p90']} "
                     f"| {or_na(values, 'hosted_min')}")
    notices = [annotation("slot-budget repos", "\n".join(repos))]

    title = "slot-budget setup timing"
    header = ("workflow | jobs | time-to-first-step p50 (min) "
              "| job duration p50 (min) | setup_fraction_p50")
    rows = []
    for workflow, values in sorted(report.get("setup_timing", {}).items()):
        rows.append(f"{workflow} | {values['jobs']} "
                    f"| {values['time_to_first_step_p50_min']} "
                    f"| {values['job_duration_p50_min']} "
                    f"| {values['setup_fraction_p50']}")

    chunks, current = [], []
    truncated = any("truncat" in str(error).lower()
                    for error in report.get("errors", []))
    for row in rows:
        candidate = "\n".join([header, *current, row])
        if len(annotation(title, candidate)) > MAX_ANNOTATION_LENGTH:
            if current:
                chunks.append(current)
                current = []
                candidate = "\n".join([header, row])
            if len(annotation(title, candidate)) > MAX_ANNOTATION_LENGTH:
                low, high = 0, len(row)
                while low < high:
                    mid = (low + high + 1) // 2
                    shortened = row[:mid] + "..."
                    candidate = "\n".join([header, shortened])
                    if len(annotation(title, candidate)) <= MAX_ANNOTATION_LENGTH:
                        low = mid
                    else:
                        high = mid - 1
                row = row[:low] + "..."
                truncated = True
            current.append(row)
        else:
            current.append(row)
    if current:
        chunks.append(current)
    if not chunks:
        chunks = [["No setup timing rows"]]
    if len(chunks) > MAX_SETUP_ANNOTATIONS:
        chunks = chunks[:MAX_SETUP_ANNOTATIONS]
        truncated = True
    notices.extend(annotation(title, "\n".join([header, *chunk]))
                    for chunk in chunks)

    errors = report.get("errors", [])
    partial = bool(errors or report.get("partial_reason"))
    date = run_date or dt.datetime.now(dt.timezone.utc).date().isoformat()
    org = report.get("org") or {}
    read_errors = len(errors) if "errors" in report else "n/a"
    otherwise = "no" if "errors" in report else "n/a"  # unknown is not "no"
    status = (f"Run date: {date}; partial: {'yes' if partial else otherwise}; "
              f"truncated: {'yes' if truncated else otherwise}; "
              f"read errors (incl. truncation): {read_errors}\n"
              "Hosted concurrency (sampled repositories only, not org-wide): "
              f"cap: {or_na(org, 'cap')}; "
              f"peak: {or_na(org, 'peak')} at {or_na(org, 'peak_at')}; "
              f"p95 (time-weighted): {or_na(org, 'p95')}; "
              f"headroom at peak: {or_na(org, 'headroom')} slots "
              f"({or_na(org, 'headroom_pct')}%); "
              f"headroom at p95: {or_na(org, 'p95_headroom')} slots; "
              "jobs excluded (no runner assigned): "
              f"{or_na(org, 'excluded_no_runner')}")
    notices.append(annotation("slot-budget status", status))
    return notices


def gh(path, budget_start=None, budget_minutes=0):
    transient, limited = list(RETRY_DELAYS), list(RATE_DELAYS)
    while True:
        timeout = remaining_budget(budget_start, budget_minutes)
        if timeout is not None and timeout <= 0:
            raise BudgetExceeded
        try:
            r = subprocess.run(["gh", "api", path], capture_output=True, text=True,
                               timeout=timeout)
        except subprocess.TimeoutExpired as e:
            if timeout is not None:
                raise BudgetExceeded from e
            raise FetchError(f"gh api {path}: request timed out") from e
        if not r.returncode:
            break
        e = r.stderr.lower()
        if "rate limit" in e and limited:
            delay = limited.pop(0)
        elif transient and any(t in e for t in TRANSIENT_ERRORS):
            delay = transient.pop(0)
        else:
            raise FetchError(f"gh api {path}: {r.stderr.strip() or r.returncode}")
        remaining = remaining_budget(budget_start, budget_minutes)
        if remaining is not None:
            if remaining <= 0:
                raise BudgetExceeded
            delay = min(delay, remaining)
        time.sleep(delay)
        check_budget(budget_start, budget_minutes)
    try:
        return json.loads(r.stdout)
    except ValueError as e:
        raise FetchError(f"gh api {path}: bad JSON: {e}")


def paged(path, key, budget_start=None, budget_minutes=0):
    out, page = [], 1
    while True:
        sep = "&" if "?" in path else "?"
        check_budget(budget_start, budget_minutes)
        d = gh(f"{path}{sep}per_page=100&page={page}",
               budget_start, budget_minutes)
        check_budget(budget_start, budget_minutes)
        items = d.get(key, [])
        out += items
        if len(items) < 100:
            return out
        page += 1


def fetch_run_jobs(org, repo, runs, workers, budget_start=None, budget_minutes=0):
    """Yield (run, jobs or FetchError) in the order of runs, fetching up to
    `workers` runs at once. When the budget expires, fetched runs are still
    yielded, the others are dropped, and BudgetExceeded is raised last."""
    todo, window, expired = collections.deque(runs), collections.deque(), False
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        while todo or window:
            while todo and len(window) < 2 * workers:
                if budget_start is not None and budget_spent(budget_start, budget_minutes):
                    expired = True
                    break
                r = todo.popleft()
                window.append((r, pool.submit(
                    paged, f"repos/{org}/{repo}/actions/runs/{r['id']}/jobs", "jobs",
                    budget_start, budget_minutes)))
            if expired:
                todo.clear()
                window = collections.deque(
                    (r, f) for r, f in window if not f.cancel())
                if not window:
                    break
            r, future = window.popleft()
            try:
                result = future.result()
            except BudgetExceeded:
                expired = True
                continue
            except FetchError as e:
                result = e
            yield r, result
    finally:
        pool.shutdown(cancel_futures=True)
    if expired:
        raise BudgetExceeded


def live_jobs(org, repo, days, errors, max_runs=0, progress=None,
              budget_start=None, budget_minutes=0, workers=4):
    progress = progress or (lambda m: None)
    today = dt.datetime.now(dt.timezone.utc).date()
    runs, more = {}, ""
    # One query per UTC day; a day at RUN_CAP is split into hours, newest first.
    pending = [(today - dt.timedelta(days=i)).isoformat() for i in range(days + 1)]
    while pending:
        if budget_start is not None and budget_spent(budget_start, budget_minutes):
            budget_error(errors, budget_minutes)
            return
        created = pending.pop(0)
        try:
            found = paged(f"repos/{org}/{repo}/actions/runs?status=completed&created={created}",
                          "workflow_runs", budget_start, budget_minutes)
        except BudgetExceeded:
            budget_error(errors, budget_minutes)
            return
        except FetchError as e:
            errors.append(str(e))
            continue
        for r in found:
            runs.setdefault(r["id"], r)
        if len(found) < RUN_CAP:
            continue
        if ".." in created:
            errors.append(f"{repo}: {created[:13]} truncated at the "
                          f"{RUN_CAP}-run API cap (partial)")
        elif max_runs and len(runs) > max_runs:
            more = "+"  # truncated to max_runs below anyway; save the queries
        else:
            pending[:0] = [f"{created}T{h:02d}:00:00Z..{created}T{h:02d}:59:59Z"
                           for h in reversed(range(24))]
    total = len(runs)
    if max_runs and total > max_runs:
        errors.append(f"{repo}: truncated to {max_runs} of {total}{more} runs (partial)")
    progress(f"{repo}: {min(total, max_runs) if max_runs else total} runs to fetch")
    fetched = fetch_run_jobs(org, repo, list(runs.values())[:max_runs or None],
                             workers, budget_start, budget_minutes)
    try:
        for n, (r, js) in enumerate(fetched, 1):
            if n % 100 == 0:
                progress(f"{repo}: {n} runs done")
            if isinstance(js, FetchError):
                errors.append(str(js))
                continue
            base = {"repo": repo, "workflow": r.get("name", "?"), "run_id": r["id"]}
            yield base
            for j in js:
                yield {**base, "started_at": j.get("started_at"),
                       "completed_at": j.get("completed_at"),
                       "labels": j.get("labels"),
                       "runner_group_name": j.get("runner_group_name"),
                       # Copied only when present: a missing key means unknown.
                       **{k: j[k] for k in ("runner_id", "conclusion") if k in j},
                       **job_timing(j)}
    except BudgetExceeded:
        budget_error(errors, budget_minutes)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--org", default="tuna-os")
    ap.add_argument("--repos", default=DEFAULT_REPOS)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--cap", type=int, default=180)
    ap.add_argument("--jobs-file", help="offline JSONL input (see module doc)")
    ap.add_argument("--annotations", nargs="?", const="slot-budget.json",
                    help="print check-run notices from a report JSON file")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out-md", help="write the markdown report to FILE")
    ap.add_argument("--out-json", help="write the JSON report to FILE")
    ap.add_argument("--dump-jobs", help="append fetched records to FILE as JSONL")
    ap.add_argument("--max-runs-per-repo", type=int, default=0,
                    help="fetch jobs for at most N runs per repo (0 = all)")
    ap.add_argument("--budget-minutes", type=parse_budget_minutes, default=60,
                    help="stop fetching after N minutes (0 = unlimited)")
    ap.add_argument("--workers", type=parse_workers, default=4,
                    help="fetch jobs of up to N runs at once (default 4)")
    args = ap.parse_args(argv)
    budget_start = time.monotonic()
    if args.annotations is not None:
        with open(args.annotations) as f:
            report = json.load(f)
        for line in render_annotations(report):
            print(line)
        return 0
    errors, jobs = [], []
    if args.jobs_file:
        with open(args.jobs_file) as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    if "error" in rec:
                        errors.append(rec["error"])
                    else:
                        jobs.append(rec)
    else:
        def progress(m):
            print(m, file=sys.stderr, flush=True)
        dump = open(args.dump_jobs, "a") if args.dump_jobs else None
        try:
            for repo in filter(None, args.repos.split(",")):
                if budget_spent(budget_start, args.budget_minutes):
                    reason = f"time budget of {args.budget_minutes:g} min spent; results partial"
                    new_reason = reason not in errors
                    reason = budget_error(errors, args.budget_minutes)
                    if dump and new_reason:
                        dump.write(json.dumps({"error": reason}) + "\n")
                        dump.flush()
                    break
                n_err = len(errors)
                for rec in live_jobs(args.org, repo, args.days, errors,
                                     args.max_runs_per_repo, progress,
                                     budget_start, args.budget_minutes,
                                     args.workers):
                    jobs.append(rec)
                    if dump:
                        dump.write(json.dumps(rec) + "\n")
                if dump:
                    for e in errors[n_err:]:
                        dump.write(json.dumps({"error": e}) + "\n")
                    dump.flush()
        finally:
            if dump:
                dump.close()
    a = aggregate(jobs, args.cap)
    a["errors"] = errors
    a["partial_reason"] = next(
        (e for e in errors if e.startswith("time budget of ")
         and e.endswith(" min spent; results partial")), None)
    md, js = render(a), json.dumps(a, indent=2)
    if args.out_md:
        with open(args.out_md, "w") as f:
            f.write(md + "\n")
    if args.out_json:
        with open(args.out_json, "w") as f:
            f.write(js + "\n")
    if not (args.out_md or args.out_json):
        print(js if args.json else md)
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
