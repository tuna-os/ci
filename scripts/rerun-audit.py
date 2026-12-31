#!/usr/bin/env python3
"""Rerun / dispatch-as-retry audit (issue #33).

Read-only. Per repo and workflow, over a --days window, reports:
 (i)   runs with run_attempt>1, classified from the failed jobs of
       attempt N-1 vs attempt N: 'deterministic-red' (same job name
       failed in both) or 'flake-recovered' (failed, then passed);
       with the job-minutes of the rerun attempt for each category;
 (ii)  dispatch-as-retry: a workflow_dispatch/push run of the same
       workflow and head_sha starting within 6h after a failed run;
 (iii) flake candidates: jobs recovered by a rerun >= 2 times;
 (iv)  one detail line per run with run_attempt>1: attempt count and, for
       each rerun attempt, its triggering actor (auto = bot, manual =
       anyone else) and its category against the attempt before it; then
       per repo the runs rerun automatically more than once and the runs
       with a deterministic-red rerun in any attempt pair.

Usage: scripts/rerun-audit.py [--repos a,b] [--days 7]
       scripts/rerun-audit.py --json-dir DIR [--check --max N]
Offline layout: DIR/<repo>/runs.json (list of run objects),
DIR/<repo>/jobs-<run_id>-<attempt>.json (list of job objects) and
DIR/<repo>/attempt-<run_id>-<attempt>.json (run-attempt object).
Exit non-zero only with --check when deterministic-red reruns > --max.
Needs `gh` (read-only) for live mode. Stdlib only.
"""
import argparse, collections, datetime as dt, json, pathlib, re, subprocess, sys, time

DEFAULT_REPOS = ("tuna-desktop,installer,tunaOS,tuna-mail,spindle,"
                 "escape-hatch,gtk-office-suite,tunaos-packages")
RETRY_WINDOW_H = 6
RETRY_EVENTS = ("workflow_dispatch", "push")
BAD = ("failure", "timed_out", "startup_failure")
# tuna-os/tunaos Live Overlay Artifacts. Its run-name gives runs different
# titles, so the workflow is recognised by its file.
LIVE_OVERLAY = ".github/workflows/live-overlay.yml"
# Its per-cell run title (tunaos#6540):
# "Live Overlay <variant>:<flavor> <base index digest>".
CELL_TITLE = re.compile(r"Live Overlay [\w.-]+:[\w.-]+(\s+\S+)?\s*")


def ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def job_minutes(j):
    if not (j.get("started_at") and j.get("completed_at")):
        return 0.0
    return max(0.0, (ts(j["completed_at"]) - ts(j["started_at"])).total_seconds() / 60)


def is_live_overlay(run):
    return run.get("path", "").split("@")[0] == LIVE_OVERLAY


def cell_title(run):
    """The run title if it names a Live Overlay cell, else None."""
    title = run.get("display_title") or ""
    return title if is_live_overlay(run) and CELL_TITLE.fullmatch(title) else None


def workflow_name(run):
    """Report group. The API returns the run title as `name` for a run of a
    workflow with run-name, so Live Overlay runs are grouped by their file."""
    return "Live Overlay Artifacts" if is_live_overlay(run) else run.get("name", "?")


def classify_rerun(prev_jobs, cur_jobs):
    """Return {job_name: (category, rerun_minutes)} for jobs that failed
    in the previous attempt. category: deterministic-red | flake-recovered
    | other (skipped/cancelled/absent in the rerun)."""
    cur = collections.defaultdict(list)
    for j in cur_jobs:
        cur[j["name"]].append(j)
    out = {}
    for name in {j["name"] for j in prev_jobs if j.get("conclusion") in BAD}:
        now = cur.get(name, [])
        mins = sum(job_minutes(j) for j in now)
        if any(j.get("conclusion") in BAD for j in now):
            out[name] = ("deterministic-red", mins)
        elif now and all(j.get("conclusion") == "success" for j in now):
            out[name] = ("flake-recovered", mins)
        else:
            out[name] = ("other", mins)
    return out


def run_category(classified):
    """Reduce a classify_rerun() result to one category for the attempt."""
    cats = {c for c, _ in classified.values()}
    return ("deterministic-red" if "deterministic-red" in cats else
            "flake-recovered" if "flake-recovered" in cats else "other")


def is_bot(actor):
    return actor.get("type") == "Bot" or actor["login"].endswith("[bot]")


def rerun_detail(run, get_jobs, get_attempt, warnings):
    """Describe every rerun attempt of a run. Data that cannot be fetched
    is reported as unknown, with a line appended to `warnings`."""
    attempts = []
    for n in range(2, run["run_attempt"] + 1):
        where = f"run {run['id']} attempt {n}"
        login, auto, category = "unknown", None, "unknown"
        try:
            actor = get_attempt(run, n).get("triggering_actor")
            if actor and actor.get("login"):
                login, auto = actor["login"], is_bot(actor)
            else:
                warnings.append(f"{where}: actor unknown: no triggering_actor")
        except FetchError as e:
            warnings.append(f"{where}: actor unknown: {e}")
        try:
            category = run_category(classify_rerun(get_jobs(run, n - 1), get_jobs(run, n)))
        except FetchError as e:
            warnings.append(f"{where}: category unknown: {e}")
        attempts.append({"attempt": n, "actor": login, "auto": auto,
                         "category": category})
    return {"id": run["id"], "attempts": run["run_attempt"], "reruns": attempts}


def remember(get_jobs):
    """Cache get_jobs results and failures, so that consecutive attempt
    pairs do not fetch (or retry) the same attempt twice."""
    seen = {}

    def get(run, attempt):
        key = (run["id"], attempt)
        if key not in seen:
            try:
                seen[key] = get_jobs(run, attempt)
            except FetchError as e:
                seen[key] = e
        if isinstance(seen[key], FetchError):
            raise seen[key]
        return seen[key]
    return get


def find_dispatch_retries(runs, window_h=RETRY_WINDOW_H):
    """Return [(retry_run, failed_run)]: a RETRY_EVENTS run (attempt 1)
    of the same workflow and head_sha starting within window_h after a
    failed run of that workflow ended. A run with a Live Overlay cell
    title is a retry only of a failed run with the same title; other
    titles are per-cell fan-out."""
    out = []
    failed = collections.defaultdict(list)
    for f in runs:
        if f.get("conclusion") in BAD:
            failed[(f.get("workflow_id"), f.get("head_sha"))].append(f)
    for r in runs:
        if r.get("event") not in RETRY_EVENTS or r.get("run_attempt", 1) != 1:
            continue
        start = ts(r.get("run_started_at") or r["created_at"])
        for f in failed.get((r.get("workflow_id"), r.get("head_sha")), ()):
            if f["id"] == r["id"]:
                continue
            title = cell_title(r)
            if title and f.get("display_title") != title:
                continue
            end = ts(f.get("updated_at") or f["created_at"])
            if dt.timedelta(0) <= start - end <= dt.timedelta(hours=window_h):
                out.append((r, f))
                break
    return out


def no_attempts(run, attempt):
    raise FetchError("no run-attempt source")


def audit_repo(runs, get_jobs, skipped=None, get_attempt=no_attempts, warnings=None):
    """runs: parsed run dicts; get_jobs(run, attempt) -> job dicts;
    get_attempt(run, attempt) -> run-attempt dict.
    A run whose jobs cannot be fetched (FetchError) is skipped and its
    id appended to `skipped` (if given). The counts compare the last two
    attempts; "details" covers every attempt, and what is missing there
    only adds to `warnings` (if given). Returns {workflow: stats}."""
    skipped = skipped if skipped is not None else []
    warnings = warnings if warnings is not None else []
    wf = collections.defaultdict(lambda: {
        "runs": 0, "reruns": 0, "deterministic-red": 0, "flake-recovered": 0,
        "other": 0, "det_min": 0.0, "flake_min": 0.0,
        "retries": 0, "retry_failed": 0, "retry_min": 0.0,
        "recovered_jobs": collections.Counter(), "details": []})
    for r in runs:
        wf[workflow_name(r)]["runs"] += 1
    for r in runs:
        n = r.get("run_attempt", 1)
        if n <= 1:
            continue
        s = wf[workflow_name(r)]
        run_jobs = remember(get_jobs)
        s["details"].append(rerun_detail(r, run_jobs, get_attempt, warnings))
        try:
            cl = classify_rerun(run_jobs(r, n - 1), run_jobs(r, n))
        except FetchError:
            skipped.append(r["id"])
            continue
        s["reruns"] += 1
        for name, (c, m) in cl.items():
            if c == "deterministic-red":
                s["det_min"] += m
            elif c == "flake-recovered":
                s["flake_min"] += m
                s["recovered_jobs"][name] += 1
        s[run_category(cl)] += 1
    for r, _ in find_dispatch_retries(runs):
        s = wf[workflow_name(r)]
        try:
            mins = sum(job_minutes(j) for j in get_jobs(r, r.get("run_attempt", 1)))
        except FetchError:
            skipped.append(r["id"])
            continue
        s["retries"] += 1
        s["retry_failed"] += r.get("conclusion") in BAD
        s["retry_min"] += mins
    return dict(wf)


def flake_candidates(stats, minimum=2):
    c = collections.Counter()
    for wf, s in stats.items():
        for job, n in s["recovered_jobs"].items():
            c[(wf, job)] += n
    return sorted(((k, n) for k, n in c.items() if n >= minimum),
                  key=lambda x: -x[1])


def detail_line(d):
    how = {True: " (auto)", False: " (manual)", None: ""}
    return f"    run {d['id']}: {d['attempts']} attempts; " + "; ".join(
        f"#{a['attempt']} by {a['actor']}{how[a['auto']]}: {a['category']}"
        for a in d["reruns"])


def repo_rerun_lines(stats):
    """Per-repo answers: automatic reruns > 1, any deterministic-red pair."""
    details = [d for s in stats.values() for d in s["details"]]

    def line(label, match):
        ids = [str(d["id"]) for d in details if match(d["reruns"])]
        return f"  {label}: {len(ids)} runs" + (f" ({', '.join(ids)})" if ids else "")

    def incomplete(reruns):
        return any(a["auto"] is None or a["category"] == "unknown" for a in reruns)

    out = [line("rerun automatically more than once",
                lambda reruns: sum(a["auto"] is True for a in reruns) > 1),
           line("with a deterministic-red rerun in any attempt",
                lambda reruns: any(a["category"] == "deterministic-red" for a in reruns))]
    if any(incomplete(d["reruns"]) for d in details):
        out.append(line("incomplete rerun detail (unknown above)", incomplete))
    return out


def render(repo, stats):
    out = [f"\n== {repo}"]
    for wf, s in sorted(stats.items()):
        if not (s["reruns"] or s["retries"] or s["details"]):
            continue
        rate = f"{100 * s['retry_failed'] / s['retries']:.0f}%" if s["retries"] else "-"
        out.append(f"  {wf}: {s['runs']} runs; {s['reruns']} reruns "
                   f"(deterministic-red {s['deterministic-red']} / {s['det_min']:.1f} min, "
                   f"flake-recovered {s['flake-recovered']} / {s['flake_min']:.1f} min, "
                   f"other {s['other']}); dispatch-retries {s['retries']} "
                   f"(failed {rate}, {s['retry_min']:.1f} min)")
        out += [detail_line(d) for d in s["details"]]
    for (wf, job), n in flake_candidates(stats):
        out.append(f"  flake candidate: {wf} / {job}: recovered by rerun {n}x")
    if len(out) == 1:
        out.append("  no reruns or dispatch retries")
    out += repo_rerun_lines(stats)
    return "\n".join(out)


class FetchError(Exception):
    """A gh/API fetch failed; results would be incomplete."""


RUNS_CAP = 1000  # the runs-list API returns at most 1000 results per query


RETRY_DELAYS = (2, 5, 10)  # backoff before retries 1..3


def transient(stderr):
    e = stderr.lower()
    return "http 5" in e or "timeout" in e or "timed out" in e


def gh(path):
    for delay in (*RETRY_DELAYS, None):
        r = subprocess.run(["gh", "api", path], capture_output=True, text=True)
        if not r.returncode:
            break
        if delay is None or not transient(r.stderr):
            raise FetchError(f"gh api {path}: {r.stderr.strip() or r.returncode}")
        time.sleep(delay)
    try:
        return json.loads(r.stdout)
    except ValueError as e:
        raise FetchError(f"gh api {path}: bad JSON: {e}")


def utcnow():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def window(days, now):
    """(start, end) of the report: 00:00 UTC `days` days ago until `now`."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight - dt.timedelta(days=days), now


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def slice_runs(repo, start, end):
    """Completed runs created from start to end (both inclusive). A range
    that reaches RUNS_CAP is split in two until each part is under it."""
    second = dt.timedelta(seconds=1)
    splittable = end > start
    out, page = [], 1
    while True:
        d = gh(f"repos/tuna-os/{repo}/actions/runs?status=completed"
               f"&created={stamp(start)}..{stamp(end)}&per_page=100&page={page}")
        rs = d.get("workflow_runs", [])
        out += rs
        over = d.get("total_count", 0) > RUNS_CAP
        if splittable and (over or len(out) >= RUNS_CAP):
            break
        if len(rs) < 100 or len(out) >= RUNS_CAP:
            if over or len(out) >= RUNS_CAP:
                print(f"WARNING: {repo}: {stamp(start)} hit the {RUNS_CAP}-run "
                      "API cap; slice truncated", file=sys.stderr)
            return out
        page += 1
    mid = start + second * ((end - start) // second // 2)
    return slice_runs(repo, start, mid) + slice_runs(repo, mid + second, end)


def live_runs(repo, start, end):
    """One slice per UTC day, newest first, split further at the API cap."""
    seen = {}
    day = end.replace(hour=0, minute=0, second=0, microsecond=0)
    while day + dt.timedelta(days=1) > start:
        last = day + dt.timedelta(days=1, seconds=-1)
        for r in slice_runs(repo, max(day, start), min(last, end)):
            seen.setdefault(r["id"], r)
        day -= dt.timedelta(days=1)
    return list(seen.values())


def live_jobs(repo):
    def get(run, attempt):
        out, page = [], 1
        while True:
            d = gh(f"repos/tuna-os/{repo}/actions/runs/{run['id']}/attempts/"
                   f"{attempt}/jobs?per_page=100&page={page}")
            js = d.get("jobs", [])
            out += js
            if len(js) < 100:
                return out
            page += 1
    return get


def live_attempt(repo):
    def get(run, attempt):
        return gh(f"repos/tuna-os/{repo}/actions/runs/{run['id']}/attempts/{attempt}")
    return get


def dir_source(base, repo):
    d = base / repo
    runs = json.loads((d / "runs.json").read_text()) if (d / "runs.json").exists() else []

    def get(run, attempt):
        f = d / f"jobs-{run['id']}-{attempt}.json"
        return json.loads(f.read_text()) if f.exists() else []

    def get_attempt(run, attempt):
        f = d / f"attempt-{run['id']}-{attempt}.json"
        if not f.exists():
            raise FetchError(f"{f.name} not found")
        return json.loads(f.read_text())
    return runs, get, get_attempt


def main(argv=None, source=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos", default=DEFAULT_REPOS)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--json-dir", help="offline input dir (see module doc)")
    ap.add_argument("--max", type=int, default=0,
                    help="allowed deterministic-red reruns for --check")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if deterministic-red reruns exceed --max")
    a = ap.parse_args(argv)
    det, errors = 0, []
    live = not (source or a.json_dir)
    if live:
        start, end = window(a.days, utcnow())
        print(f"window: {stamp(start)} to {stamp(end)} (completed runs by "
              "creation time, inclusive)", flush=True)
    for repo in a.repos.split(","):
        try:
            if source:
                runs, get, *extra = source(repo, a.days)
            elif a.json_dir:
                runs, get, *extra = dir_source(pathlib.Path(a.json_dir), repo)
            else:
                runs, get = live_runs(repo, start, end), live_jobs(repo)
                extra = [live_attempt(repo)]
            print(f"INFO: {repo}: {len(runs)} runs, "
                  f"{sum(1 for r in runs if r.get('run_attempt', 1) > 1)} "
                  "reruns", file=sys.stderr, flush=True)
            skipped, warnings = [], []
            stats = audit_repo(runs, get, skipped, *extra, warnings=warnings)
            for w in warnings:
                print(f"WARNING: {repo}: {w}", file=sys.stderr, flush=True)
            if skipped:
                print(f"WARNING: {repo}: skipped {len(skipped)} runs after "
                      "fetch errors", file=sys.stderr, flush=True)
        except FetchError as e:
            errors.append(repo)
            print(f"ERROR: {repo}: {e}", file=sys.stderr, flush=True)
            continue
        det += sum(s["deterministic-red"] for s in stats.values())
        print(render(repo, stats), flush=True)
    print(f"\ndeterministic-red reruns total: {det}")
    if errors:
        print(f"FAIL: fetch failed for {', '.join(errors)}; results incomplete",
              file=sys.stderr)
        return 2
    if a.check and det > a.max:
        print(f"FAIL: {det} > --max {a.max}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
