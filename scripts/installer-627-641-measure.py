#!/usr/bin/env python3
"""Reproducible collector and verifier for tuna-os/installer #627/#641 (#209).

Collects workflow runs, list/by-day aggregates, per-job timing samples,
dev-push checks, and Flatpak gate git/PR/compare verification for
`e2e.yml` and `flatpak.yml` via documented GitHub REST APIs (honouring
`GH_TOKEN`/`GITHUB_TOKEN` when set, or falling back to public
unauthenticated access) plus `git` diffs against `dev`. Also supports
`--verify-summary` to audit a committed JSON summary offline.

Stdlib only; unit tests live in tests/test_installer_627_641_measure.py.
"""
import argparse
import json
import os
import pathlib
import re
import statistics
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone

SKIP_RE = re.compile(r"^(docs/|frontends/|\.tekton/|[^/]+\.md$)")
WINDOW_START = "2026-12-21T16:04:06Z"
WINDOW_END = "2026-12-28T23:40:16Z"
CUTOVER_E2E = "2026-12-21T22:01:00Z"
CUTOVER_FLATPAK = "2026-12-21T22:50:00Z"
CUTOVER_641_COMMIT = "f0918a7970245c8bd92b78039223a8c350cf5426"
CUTOVER_641_MERGED_AT = "2026-12-21T22:50:58Z"

DEFAULT_SAMPLE_RUN_IDS = {
    "e2e_before": [50845122010, 50870901731, 50909454738],
    "e2e_after": [
        50911781335, 50924898293, 50945188379, 50963798228, 50997851547,
        51007681260, 51027328456, 51044554093, 51071452119, 51097478869,
        51157696042, 51192553171, 51220189770, 51315474012, 51351911744,
        51934478388, 52395756303, 52398630197,
    ],
    "flatpak_before": [50845121890, 50873628007, 50917423885],
    "flatpak_after": [
        50924898360, 50943056909, 50962626623, 50992349960, 51006974834,
        51018034929, 51031732338, 51053678162, 51083352065, 51111851676,
        51161384699, 51194369213, 51226020052, 51316361909, 51620005638,
        51947462977, 52395879435, 52401092449,
    ],
    "flatpak_dev_push": [50957016543, 51327672562, 51936007815, 52403301832],
    "flatpak_gating_extra": [
        50931958142, 51027328342, 51028111319, 51044554314, 51048881755,
        51052630204, 51157696008, 51260093264, 51323733837, 51351911676,
        51833872224, 51934478387, 52395928940, 52410209877, 52410244331,
    ],
}
DEFAULT_DETAIL_RUN_IDS = {51044554093, 50924898360}

CHANGES_METADATA = [
    {
        "pr": "tuna-os/installer#627",
        "merged_at": "2026-12-21T22:01Z",
        "commit": "b76209ade",
        "summary": "Added E2E gate in .github/workflows/e2e.yml and set install max-parallel: 6",
    },
    {
        "pr": "tuna-os/installer#641",
        "merged_at": "2026-12-21T22:50Z",
        "commit": "f0918a797",
        "summary": "Added Flatpak gate in .github/workflows/flatpak.yml and set e2e.yml fail-fast to pull_request only",
    },
]

BASELINE_619 = {
    "source": "docs/fanout-audit.md (2026-12-20, issue #6 / installer#619)",
    "wall_min": "144-149",
    "jobs_per_run": "12-16",
    "job_min_per_run": "32-44",
    "max_job_min": "7-9",
    "queue_wait_min": "not numerically recorded (noted as mostly queue wait)",
}

FIELD_SOURCES = {
    "e2e_yml.before_627_list_2026_12_21_1604_to_2200Z": "GET /repos/{repo}/actions/workflows/e2e.yml/runs filtered to pull_request in [WINDOW_START, CUTOVER_E2E)",
    "e2e_yml.after_627_list_2026_12_21_2201_to_2026_12_28_2340Z": "GET /repos/{repo}/actions/workflows/e2e.yml/runs filtered to pull_request in [CUTOVER_E2E, WINDOW_END]",
    "flatpak_yml.before_641_list_2026_12_21_1604_to_2249Z": "GET /repos/{repo}/actions/workflows/flatpak.yml/runs filtered to pull_request in [WINDOW_START, CUTOVER_FLATPAK)",
    "flatpak_yml.after_641_list_2026_12_21_2250_to_2026_12_28_2340Z": "GET /repos/{repo}/actions/workflows/flatpak.yml/runs filtered to pull_request in [CUTOVER_FLATPAK, WINDOW_END]",
    "job_samples_and_inline_jobs": "GET /repos/{repo}/actions/runs/{id}/jobs?per_page=100 (job_min, max_job_exec_min, wall_*, queue_wait, label_wait_min, inline jobs)",
    "after_641_gating_check_33_prs.job_names_and_skipped_job_names": "GET /repos/{repo}/actions/runs/{id}/jobs?per_page=100 (partitioned by conclusion != 'skipped' vs == 'skipped')",
    "after_641_gating_check_33_prs.pr": "workflow_run.pull_requests[0].number, or GET /repos/{repo}/pulls?state=all / GET /repos/{repo}/commits/{head_sha}/pulls",
    "after_641_gating_check_33_prs.merge_base_and_changed_files": "git merge-base dev <head_sha> and git diff --no-renames --name-only <merge_base> <head_sha>",
    "after_641_gating_check_33_prs.gate_investigation": "GET /repos/{repo}/pulls/{pr} (created_at, base.sha), GET /repos/{repo}/compare/{base_sha}...{cutover_641_commit}, and git merge-tree --write-tree",
    "combined_per_pr": "Sum of per-workflow sample metrics (e2e_yml + flatpak_yml)",
}


def parse_time(ts):
    """Parse an ISO-8601 UTC timestamp string into an aware datetime."""
    if not ts:
        return None
    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def pct(vals, p):
    """Nearest-rank percentile matching scripts/measure.py, rounded to 0.1."""
    if not vals:
        return None
    ordered = sorted(vals)
    idx = min(len(ordered) - 1, int(round(p / 100 * (len(ordered) - 1))))
    return round(ordered[idx], 1)


def first_non_skipped(paths):
    """Return the first path not matched by Flatpak gate's skip regex, or None."""
    for path in paths:
        if not SKIP_RE.match(path):
            return path
    return None


def summarize_run_jobs(run, jobs):
    """Compute per-run wall/queue/exec summary and per-job wait/exec records."""
    ran_jobs = []
    skipped = 0
    for job in jobs:
        if job.get("conclusion") == "skipped":
            skipped += 1
            continue
        created = parse_time(job.get("created_at"))
        started = parse_time(job.get("started_at"))
        ended = parse_time(job.get("completed_at"))
        if not (created and started and ended and ended >= started):
            continue
        wait_min = round((started - created).total_seconds() / 60, 1)
        exec_min = round((ended - started).total_seconds() / 60, 1)
        ran_jobs.append({
            "name": job.get("name"),
            "conclusion": job.get("conclusion"),
            "labels": list(job.get("labels") or []),
            "created_at": job.get("created_at"),
            "started_at": job.get("started_at"),
            "completed_at": job.get("completed_at"),
            "wait_min": wait_min,
            "exec_min": exec_min,
        })

    run_created = parse_time(run.get("created_at"))
    starts = [parse_time(j["started_at"]) for j in ran_jobs]
    ends = [parse_time(j["completed_at"]) for j in ran_jobs]
    execs = [(e - s).total_seconds() / 60 for s, e in zip(starts, ends)]
    record = {
        "id": run.get("id"),
        "created_at": run.get("created_at"),
        "conclusion": run.get("conclusion"),
        "jobs_ran": len(ran_jobs),
        "jobs_skipped": skipped,
        "job_min": round(sum(execs), 1),
        "max_job_exec_min": round(max(execs), 1) if execs else 0.0,
        "wall_created_to_end_min": (
            round((max(ends) - run_created).total_seconds() / 60, 1)
            if ends and run_created else None
        ),
        "wall_first_start_to_end_min": (
            round((max(ends) - min(starts)).total_seconds() / 60, 1)
            if ends and starts else None
        ),
        "initial_queue_wait_min": (
            round((min(starts) - run_created).total_seconds() / 60, 1)
            if starts and run_created else None
        ),
    }
    return record, ran_jobs


def summarize_sample(run_records, job_records):
    """Aggregate run-level and per-job distributions for a sampled run set."""
    def dist(vals, with_mean=False):
        clean = [v for v in vals if v is not None]
        out = {
            "p50": pct(clean, 50),
            "p90": pct(clean, 90),
        }
        if with_mean:
            out["mean"] = round(statistics.mean(clean), 1) if clean else None
        out["min"] = round(min(clean), 1) if clean else None
        out["max"] = round(max(clean), 1) if clean else None
        return out

    job_waits = [j["wait_min"] for j in job_records]
    job_execs = [j["exec_min"] for j in job_records]
    by_label = {}
    for job in job_records:
        key = ",".join(sorted(job.get("labels") or [])) or "(none)"
        by_label.setdefault(key, []).append(job["wait_min"])

    return {
        "runs_sampled": len(run_records),
        "jobs_ran": sum(r["jobs_ran"] for r in run_records),
        "jobs_per_run": {
            "p50": pct([r["jobs_ran"] for r in run_records], 50),
            "min": min((r["jobs_ran"] for r in run_records), default=0),
            "max": max((r["jobs_ran"] for r in run_records), default=0),
        },
        "job_min_per_run": dist([r["job_min"] for r in run_records], with_mean=True),
        "max_job_exec_min": dist([r["max_job_exec_min"] for r in run_records]),
        "wall_created_to_end_min": dist([r["wall_created_to_end_min"] for r in run_records]),
        "wall_first_start_to_end_min": dist([r["wall_first_start_to_end_min"] for r in run_records]),
        "initial_queue_wait_min": dist([r["initial_queue_wait_min"] for r in run_records]),
        "per_job_queue_wait_min": dist(job_waits),
        "per_job_exec_min": dist(job_execs),
        "label_wait_min": {
            k: {
                "jobs": len(v),
                "p50": pct(v, 50),
                "p90": pct(v, 90),
                "max": round(max(v), 1),
            }
            for k, v in sorted(by_label.items())
        },
        "runs": run_records,
    }


def summarize_run_list(runs):
    """Aggregate run counts, conclusions, updated-created spans, and by-day splits."""
    conclusions = {}
    by_day = {}
    all_spans = []
    att1_spans = []
    for run in runs:
        conc = run.get("conclusion") or "unknown"
        conclusions[conc] = conclusions.get(conc, 0) + 1
        day = (run.get("created_at") or "")[:10]
        day_entry = by_day.setdefault(day, {"runs": 0, "non_cancelled": 0, "_spans": []})
        day_entry["runs"] += 1
        if conc != "cancelled":
            day_entry["non_cancelled"] += 1
            created = parse_time(run.get("created_at"))
            updated = parse_time(run.get("updated_at"))
            if created and updated and updated >= created:
                span = (updated - created).total_seconds() / 60
                all_spans.append(span)
                day_entry["_spans"].append(span)
                if run.get("run_attempt", 1) == 1:
                    att1_spans.append(span)

    def span_stats(vals, include_min=False):
        if not vals:
            return {"p50": None, "p90": None, "max": None}
        if include_min:
            return {"min": round(min(vals), 1), "p50": pct(vals, 50), "max": round(max(vals), 1)}
        return {"p50": pct(vals, 50), "p90": pct(vals, 90), "max": round(max(vals), 1)}

    return {
        "runs": len(runs),
        "conclusions": dict(sorted(conclusions.items())),
        "non_cancelled_runs": len(all_spans),
        "updated_minus_created_min": span_stats(all_spans),
        "attempt_1_runs": len(att1_spans),
        "attempt_1_updated_minus_created_min": span_stats(att1_spans),
        "by_day": {
            day: {
                "runs": entry["runs"],
                "non_cancelled": entry["non_cancelled"],
                "span_min": span_stats(entry["_spans"], include_min=True),
            }
            for day, entry in sorted(by_day.items())
        },
    }


def compute_combined_per_pr(e2e_before, fp_before, e2e_after, fp_after):
    """Combine per-workflow PR samples to match the #619 combined baseline."""
    fp_built_mins = [r["job_min"] for r in fp_after["runs"] if r["jobs_skipped"] == 0]
    fp_skip_mins = [r["job_min"] for r in fp_after["runs"] if r["jobs_skipped"] > 0]
    return {
        "note": "e2e.yml and flatpak.yml run concurrently per PR, so per-PR jobs and job-minutes sum while PR wall is bounded by the slower workflow.",
        "before_cutover_2026_12_21": {
            "jobs_per_run": e2e_before["jobs_per_run"]["p50"] + fp_before["jobs_per_run"]["p50"],
            "job_min_p50_sum": round(
                e2e_before["job_min_per_run"]["p50"] + fp_before["job_min_per_run"]["p50"], 1
            ),
            "job_min_range_of_sums": [
                round(e2e_before["job_min_per_run"]["min"] + fp_before["job_min_per_run"]["min"], 1),
                round(e2e_before["job_min_per_run"]["max"] + fp_before["job_min_per_run"]["max"], 1),
            ],
        },
        "after_cutover": {
            "jobs_per_run_building": e2e_after["jobs_per_run"]["max"] + fp_after["jobs_per_run"]["max"],
            "jobs_per_run_skipped": e2e_after["jobs_per_run"]["max"] + fp_after["jobs_per_run"]["min"],
            "job_min_p50_sum_all_sampled": round(
                e2e_after["job_min_per_run"]["p50"] + fp_after["job_min_per_run"]["p50"], 1
            ),
            "job_min_mean_sum_all_sampled": round(
                e2e_after["job_min_per_run"]["mean"] + fp_after["job_min_per_run"]["mean"], 1
            ),
            "job_min_p50_sum_building": (
                round(e2e_after["job_min_per_run"]["p50"] + pct(fp_built_mins, 50), 1)
                if fp_built_mins else None
            ),
            "job_min_range_skipped": (
                [
                    round(e2e_after["job_min_per_run"]["p50"] + min(fp_skip_mins), 1),
                    round(e2e_after["job_min_per_run"]["p50"] + max(fp_skip_mins), 1),
                ]
                if fp_skip_mins else None
            ),
        },
    }


def api_get_json(url):
    """Fetch JSON from the GitHub REST API, using GH_TOKEN/GITHUB_TOKEN if present."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "tuna-os-ci-measure",
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_workflow_runs(api_get, repo, workflow_file, window_start, window_end):
    """Fetch all workflow runs in [window_start, window_end] via created-date filter."""
    runs = []
    page = 1
    while True:
        url = (
            f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_file}/runs"
            f"?created={window_start}..{window_end}&per_page=100&page={page}"
        )
        data = api_get(url)
        batch = data.get("workflow_runs", [])
        runs.extend(batch)
        total = data.get("total_count")
        if len(batch) < 100 or (total is not None and len(runs) >= total):
            break
        page += 1
    return runs


def stratified_sample(runs, target=18):
    """Evenly spaced sample of non-cancelled runs ordered chronologically."""
    ordered = sorted(
        (r for r in runs if r.get("conclusion") != "cancelled"),
        key=lambda r: (r["created_at"], r["id"]),
    )
    if len(ordered) <= target:
        return ordered
    return [ordered[int(i * (len(ordered) - 1) / (target - 1))] for i in range(target)]


def ensure_git_commit(git_dir, sha):
    """Ensure commit `sha` is present locally, fetching from origin if missing."""
    probe = subprocess.run(
        ["git", "-C", git_dir, "cat-file", "-e", f"{sha}^{{commit}}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if probe.returncode != 0:
        subprocess.run(
            ["git", "-C", git_dir, "fetch", "--filter=blob:none", "origin", sha],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def git_changed_files(git_dir, base_ref, head_sha):
    """Return (merge_base, changed_files) against base_ref using --no-renames."""
    ensure_git_commit(git_dir, head_sha)
    mb = subprocess.check_output(
        ["git", "-C", git_dir, "merge-base", base_ref, head_sha],
        text=True,
    ).strip()
    files = subprocess.check_output(
        ["git", "-C", git_dir, "diff", "--no-renames", "--name-only", mb, head_sha],
        text=True,
    ).splitlines()
    return mb, sorted(files)


def git_is_ancestor(git_dir, ancestor_sha, descendant_sha):
    """Return True if ancestor_sha is an ancestor of descendant_sha."""
    ensure_git_commit(git_dir, ancestor_sha)
    ensure_git_commit(git_dir, descendant_sha)
    res = subprocess.run(
        ["git", "-C", git_dir, "merge-base", "--is-ancestor", ancestor_sha, descendant_sha],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return res.returncode == 0


def git_merge_tree_diff(git_dir, base_sha, head_sha):
    """Compute synthetic merge tree of (base_sha, head_sha) and diff vs base_sha."""
    ensure_git_commit(git_dir, base_sha)
    ensure_git_commit(git_dir, head_sha)
    tree_sha = subprocess.check_output(
        ["git", "-C", git_dir, "merge-tree", "--write-tree", base_sha, head_sha],
        text=True,
    ).strip().splitlines()[0]
    files = subprocess.check_output(
        ["git", "-C", git_dir, "diff-tree", "--no-commit-id", "--no-renames", "--name-only", "-r", base_sha, tree_sha],
        text=True,
    ).splitlines()
    return tree_sha, sorted(files)


def resolve_pr_numbers(api_get, repo, runs):
    """Resolve PR numbers for workflow runs via pull_requests, /pulls, or /commits/{sha}/pulls."""
    pr_map = {}
    need_sha = []
    for run in runs:
        prs = run.get("pull_requests") or []
        if prs and prs[0].get("number"):
            pr_map[run["id"]] = prs[0]["number"]
        else:
            need_sha.append(run)
    if not need_sha:
        return pr_map

    by_head_sha = {}
    for page in (1, 2):
        batch = api_get(f"https://api.github.com/repos/{repo}/pulls?state=all&per_page=100&page={page}")
        for pr in batch:
            sha = (pr.get("head") or {}).get("sha")
            if sha:
                by_head_sha[sha] = pr["number"]
        if len(batch) < 100:
            break

    for run in need_sha:
        sha = run["head_sha"]
        if sha in by_head_sha:
            pr_map[run["id"]] = by_head_sha[sha]
        else:
            pulls = api_get(f"https://api.github.com/repos/{repo}/commits/{sha}/pulls")
            if pulls:
                pr_map[run["id"]] = pulls[0]["number"]
    return pr_map


def collect_live(
    repo="tuna-os/installer",
    sample_n=18,
    git_dir=None,
    sample_ids=None,
    detail_run_ids=None,
    resample=False,
    cutover_641_commit=CUTOVER_641_COMMIT,
    api_get=None,
):
    """Collect full summary schema from GitHub REST APIs and a git clone."""
    if not git_dir:
        raise ValueError("git_dir is required to verify git merge-bases and changed files")
    api_get = api_get or api_get_json
    detail_ids = DEFAULT_DETAIL_RUN_IDS if detail_run_ids is None else set(detail_run_ids)
    selected_ids = None if resample else (sample_ids or DEFAULT_SAMPLE_RUN_IDS)

    e2e_runs = fetch_workflow_runs(api_get, repo, "e2e.yml", WINDOW_START, WINDOW_END)
    fp_runs = fetch_workflow_runs(api_get, repo, "flatpak.yml", WINDOW_START, WINDOW_END)

    def in_window(runs, start, end, event="pull_request", inclusive_end=True, branch=None):
        out = []
        for r in runs:
            ts = r.get("created_at", "")
            in_range = (start <= ts <= end) if inclusive_end else (start <= ts < end)
            if r.get("event") == event and in_range:
                if branch is None or r.get("head_branch") == branch:
                    out.append(r)
        return sorted(out, key=lambda r: (r["created_at"], r["id"]))

    e2e_before = in_window(e2e_runs, WINDOW_START, CUTOVER_E2E, inclusive_end=False)
    e2e_after = in_window(e2e_runs, CUTOVER_E2E, WINDOW_END, inclusive_end=True)
    fp_before = in_window(fp_runs, WINDOW_START, CUTOVER_FLATPAK, inclusive_end=False)
    fp_after = in_window(fp_runs, CUTOVER_FLATPAK, WINDOW_END, inclusive_end=True)
    fp_dev_pushes = in_window(
        fp_runs, CUTOVER_FLATPAK, WINDOW_END, event="push", inclusive_end=True, branch="dev"
    )

    def pick_runs(pool, key, default_n):
        if selected_ids and key in selected_ids:
            by_id = {r["id"]: r for r in pool}
            return [by_id[rid] for rid in selected_ids[key] if rid in by_id]
        return stratified_sample(pool, default_n)

    e2e_before_runs = pick_runs(e2e_before, "e2e_before", 3)
    e2e_after_runs = pick_runs(e2e_after, "e2e_after", sample_n)
    fp_before_runs = pick_runs(fp_before, "flatpak_before", 3)
    fp_after_runs = pick_runs(fp_after, "flatpak_after", sample_n)
    fp_dev_runs = pick_runs(fp_dev_pushes, "flatpak_dev_push", 4)
    if selected_ids and "flatpak_gating_extra" in selected_ids:
        fp_by_id = {r["id"]: r for r in fp_after}
        extra_runs = [fp_by_id[rid] for rid in selected_ids["flatpak_gating_extra"] if rid in fp_by_id]
        seen = {r["id"] for r in fp_after_runs}
        gate_runs = sorted(
            fp_after_runs + [r for r in extra_runs if r["id"] not in seen],
            key=lambda r: (r["created_at"], r["id"]),
        )
    else:
        gate_runs = fp_after_runs

    jobs_cache = {}

    def get_jobs(run_id):
        if run_id not in jobs_cache:
            url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100"
            jobs_cache[run_id] = api_get(url).get("jobs", [])
        return jobs_cache[run_id]

    def build_sample(runs, extra_fields=None):
        recs, jobs_all = [], []
        for run in runs:
            raw_jobs = get_jobs(run["id"])
            rec, rjobs = summarize_run_jobs(run, raw_jobs)
            if extra_fields:
                rec.update(extra_fields(run, raw_jobs))
            if run["id"] in detail_ids:
                rec["jobs"] = rjobs
            recs.append(rec)
            jobs_all.extend(rjobs)
        return summarize_sample(recs, jobs_all)

    e2e_before_sample = build_sample(e2e_before_runs)
    e2e_after_sample = build_sample(e2e_after_runs)
    fp_before_sample = build_sample(fp_before_runs)
    fp_after_sample = build_sample(fp_after_runs)
    fp_dev_sample = build_sample(
        fp_dev_runs,
        extra_fields=lambda run, raw_jobs: {
            "head_sha": run.get("head_sha"),
            "commit_title": (run.get("display_title") or "").splitlines()[0],
            "job_names": [j["name"] for j in raw_jobs if j.get("conclusion") != "skipped"],
        },
    )

    pr_numbers = resolve_pr_numbers(api_get, repo, gate_runs)
    gate_entries = []
    for run in gate_runs:
        raw_jobs = get_jobs(run["id"])
        rec, _ = summarize_run_jobs(run, raw_jobs)
        job_names = [j["name"] for j in raw_jobs if j.get("conclusion") != "skipped"]
        skipped_job_names = [j["name"] for j in raw_jobs if j.get("conclusion") == "skipped"]
        builds_skipped = len(skipped_job_names) > 0 and job_names == ["Flatpak gate"]

        head_sha = run["head_sha"]
        mb, changed = git_changed_files(git_dir, "dev", head_sha)
        first_ns = first_non_skipped(changed)
        pr_num = pr_numbers.get(run["id"])
        entry = {
            "id": run["id"],
            "created_at": run["created_at"],
            "title": (run.get("display_title") or "").splitlines()[0],
            "jobs_ran": rec["jobs_ran"],
            "jobs_skipped": rec["jobs_skipped"],
            "builds_skipped": builds_skipped,
            "job_min": rec["job_min"],
            "wall_created_to_end_min": rec["wall_created_to_end_min"],
            "initial_queue_wait_min": rec["initial_queue_wait_min"],
            "pr": pr_num,
            "head_sha": head_sha,
            "merge_base": mb,
            "merge_base_has_gate": git_is_ancestor(git_dir, cutover_641_commit, mb),
            "changed_files": changed,
            "first_non_skipped": first_ns,
            "job_names": job_names,
            "skipped_job_names": skipped_job_names,
        }
        if not builds_skipped and first_ns is None and pr_num is not None:
            pr_info = api_get(f"https://api.github.com/repos/{repo}/pulls/{pr_num}")
            pr_base_sha = pr_info["base"]["sha"]
            cmp_data = api_get(
                f"https://api.github.com/repos/{repo}/compare/{pr_base_sha}...{cutover_641_commit}"
            )
            cmp_files = sorted(f["filename"] for f in cmp_data.get("files", []))
            cmp_non_skipped = [p for p in cmp_files if not SKIP_RE.match(p)]
            tree_sha, mt_files = git_merge_tree_diff(git_dir, cutover_641_commit, head_sha)
            gate_job = next((j for j in raw_jobs if j.get("name") == "Flatpak gate"), None)
            entry["gate_investigation"] = {
                "pr_opened_at": pr_info["created_at"],
                "pr_base_sha": pr_base_sha,
                "cutover_641_merged_at": CUTOVER_641_MERGED_AT,
                "cutover_641_commit": cutover_641_commit,
                "flatpak_gate_ran": gate_job is not None,
                "flatpak_gate_conclusion": gate_job.get("conclusion") if gate_job else None,
                "f0918a797_is_ancestor_of_head": git_is_ancestor(git_dir, cutover_641_commit, head_sha),
                "merge_tree_vs_f0918a797_sha": tree_sha,
                "merge_tree_changed_files_count": len(mt_files),
                "merge_tree_non_skipped": [p for p in mt_files if not SKIP_RE.match(p)],
                "compare_base_to_641_files": cmp_files,
                "compare_base_to_641_non_skipped": cmp_non_skipped,
                "finding": (
                    "Gate defect: PR opened before #641 merged so pull_request.base.sha "
                    f"({pr_base_sha[:8]}) predated {cutover_641_commit[:9]}. GitHub ran Flatpak gate "
                    "on the synthetic merge commit containing #641, so two-dot "
                    "git diff \"$BASE\" \"$HEAD\" picked up #641's non-skipped files in "
                    f"{pr_base_sha[:8]}...{cutover_641_commit[:9]} ({', '.join(cmp_non_skipped)})."
                ),
            }
        gate_entries.append(entry)

    skipped_count = sum(1 for r in gate_entries if r["builds_skipped"])
    return {
        "provenance": (
            f"Collected via scripts/installer-627-641-measure.py from documented GitHub REST APIs "
            f"(workflow runs, run jobs, pulls, commit pulls, compare) and a git clone of {repo} "
            f"for {WINDOW_START}..{WINDOW_END}."
        ),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repo": repo,
        "changes": CHANGES_METADATA,
        "baseline_619": BASELINE_619,
        "e2e_yml": {
            "before_627_list_2026_12_21_1604_to_2200Z": summarize_run_list(e2e_before),
            "before_627_job_sample": e2e_before_sample,
            "after_627_list_2026_12_21_2201_to_2026_12_28_2340Z": summarize_run_list(e2e_after),
            "after_627_stratified_sample_18": e2e_after_sample,
        },
        "flatpak_yml": {
            "before_641_list_2026_12_21_1604_to_2249Z": summarize_run_list(fp_before),
            "before_641_job_sample": fp_before_sample,
            "after_641_list_2026_12_21_2250_to_2026_12_28_2340Z": summarize_run_list(fp_after),
            "after_641_stratified_sample_18": fp_after_sample,
            "after_641_dev_push_sample_4": fp_dev_sample,
            "after_641_gating_check_33_prs": {
                "runs_checked": len(gate_entries),
                "builds_skipped_count": skipped_count,
                "builds_ran_count": len(gate_entries) - skipped_count,
                "runs": gate_entries,
            },
        },
        "combined_per_pr": compute_combined_per_pr(
            e2e_before_sample, fp_before_sample, e2e_after_sample, fp_after_sample
        ),
        "collector_script": "scripts/installer-627-641-measure.py",
        "queries": {
            "workflow_runs_api": [
                f"GET https://api.github.com/repos/{repo}/actions/workflows/e2e.yml/runs?created={WINDOW_START}..{WINDOW_END}&per_page=100&page={{1,2}}",
                f"GET https://api.github.com/repos/{repo}/actions/workflows/flatpak.yml/runs?created={WINDOW_START}..{WINDOW_END}&per_page=100&page={{1,2}}",
            ],
            "run_jobs_api": f"GET https://api.github.com/repos/{repo}/actions/runs/{{id}}/jobs?per_page=100",
            "pr_lookup_api": [
                f"GET https://api.github.com/repos/{repo}/pulls?state=all&per_page=100&page={{1,2}}",
                f"GET https://api.github.com/repos/{repo}/commits/{{head_sha}}/pulls",
                f"GET https://api.github.com/repos/{repo}/pulls/{{pr}}",
            ],
            "compare_api": f"GET https://api.github.com/repos/{repo}/compare/{{base_sha}}...{cutover_641_commit}",
            "git_gate_verification": "git diff --no-renames --name-only $(git merge-base dev <head_sha>) <head_sha>",
            "ci_measure_equivalent": "scripts/measure.py --repos installer --days 7 (dispatched via .github/workflows/ci-measure.yml when authenticated)",
            "sampled_run_ids": selected_ids or "dynamic stratified_sample",
            "detail_run_ids": sorted(detail_ids),
            "field_sources": FIELD_SOURCES,
        },
    }


def verify_summary(summary):
    """Verify aggregate numbers, list totals, and gate/file invariants in a summary JSON."""
    errors = []
    list_blocks = [
        ("e2e_yml", "before_627_list_2026_12_21_1604_to_2200Z"),
        ("e2e_yml", "after_627_list_2026_12_21_2201_to_2026_12_28_2340Z"),
        ("flatpak_yml", "before_641_list_2026_12_21_1604_to_2249Z"),
        ("flatpak_yml", "after_641_list_2026_12_21_2250_to_2026_12_28_2340Z"),
    ]
    for wf, key in list_blocks:
        blk = summary.get(wf, {}).get(key)
        if not blk:
            errors.append(f"missing {wf}.{key}")
            continue
        if sum(blk["conclusions"].values()) != blk["runs"]:
            errors.append(f"{wf}.{key}: conclusions sum != runs")
        by_day_runs = sum(d["runs"] for d in blk["by_day"].values())
        by_day_nc = sum(d["non_cancelled"] for d in blk["by_day"].values())
        if by_day_runs != blk["runs"] or by_day_nc != blk["non_cancelled_runs"]:
            errors.append(f"{wf}.{key}: by_day totals mismatch")

    sample_blocks = [
        ("e2e_yml", "before_627_job_sample"),
        ("e2e_yml", "after_627_stratified_sample_18"),
        ("flatpak_yml", "before_641_job_sample"),
        ("flatpak_yml", "after_641_stratified_sample_18"),
        ("flatpak_yml", "after_641_dev_push_sample_4"),
    ]
    fields = (
        ("job_min", "job_min_per_run"),
        ("max_job_exec_min", "max_job_exec_min"),
        ("wall_created_to_end_min", "wall_created_to_end_min"),
        ("wall_first_start_to_end_min", "wall_first_start_to_end_min"),
        ("initial_queue_wait_min", "initial_queue_wait_min"),
    )
    for wf, key in sample_blocks:
        blk = summary[wf][key]
        runs = blk["runs"]
        if blk["runs_sampled"] != len(runs):
            errors.append(f"{wf}.{key}: runs_sampled {blk['runs_sampled']} != {len(runs)}")
        for rfield, sfield in fields:
            vals = [r[rfield] for r in runs]
            for stat_name, fn in (
                ("p50", lambda v: pct(v, 50)),
                ("p90", lambda v: pct(v, 90)),
                ("max", lambda v: round(max(v), 1)),
            ):
                if stat_name in blk[sfield] and blk[sfield][stat_name] != fn(vals):
                    errors.append(
                        f"{wf}.{key}.{sfield}.{stat_name}: {blk[sfield][stat_name]} != {fn(vals)}"
                    )
        for run in runs:
            if "jobs" in run:
                recomputed, _ = summarize_run_jobs(run, run["jobs"])
                for check_key in (
                    "jobs_ran", "job_min", "max_job_exec_min",
                    "wall_created_to_end_min", "wall_first_start_to_end_min",
                    "initial_queue_wait_min",
                ):
                    if recomputed[check_key] != run[check_key]:
                        errors.append(
                            f"{wf}.{key} run {run['id']} {check_key}: {run[check_key]} != {recomputed[check_key]}"
                        )

    gate_blk = summary["flatpak_yml"]["after_641_gating_check_33_prs"]
    gate_runs = gate_blk["runs"]
    if gate_blk["runs_checked"] != len(gate_runs):
        errors.append("gate runs_checked != len(runs)")
    if gate_blk["builds_skipped_count"] != sum(1 for r in gate_runs if r["builds_skipped"]):
        errors.append("gate builds_skipped_count mismatch")
    if gate_blk["builds_ran_count"] != sum(1 for r in gate_runs if not r["builds_skipped"]):
        errors.append("gate builds_ran_count mismatch")

    for run in gate_runs:
        rid = run["id"]
        for req in ("pr", "head_sha", "merge_base", "changed_files", "job_names", "skipped_job_names"):
            if req not in run or run[req] is None:
                errors.append(f"gate run {rid} missing {req}")
        if "changed_files" in run:
            exp_first = first_non_skipped(run["changed_files"])
            if run.get("first_non_skipped") != exp_first:
                errors.append(f"gate run {rid} first_non_skipped {run.get('first_non_skipped')} != {exp_first}")
            if run["builds_skipped"] and exp_first is not None:
                errors.append(f"skipped gate run {rid} touched non-skipped path {exp_first}")
            if not run["builds_skipped"] and exp_first is None:
                inv = run.get("gate_investigation")
                if not inv:
                    errors.append(f"built gate run {rid} has no non-skipped path and no gate_investigation")
                else:
                    for req_inv in ("pr_base_sha", "compare_base_to_641_files", "compare_base_to_641_non_skipped"):
                        if not inv.get(req_inv):
                            errors.append(f"gate run {rid} gate_investigation missing {req_inv}")
        if "job_names" in run and len(run["job_names"]) != run["jobs_ran"]:
            errors.append(f"gate run {rid} job_names len != jobs_ran")
        if "skipped_job_names" in run and len(run["skipped_job_names"]) != run["jobs_skipped"]:
            errors.append(f"gate run {rid} skipped_job_names len != jobs_skipped")

    if "combined_per_pr" not in summary:
        errors.append("missing combined_per_pr")
    else:
        exp_comb = compute_combined_per_pr(
            summary["e2e_yml"]["before_627_job_sample"],
            summary["flatpak_yml"]["before_641_job_sample"],
            summary["e2e_yml"]["after_627_stratified_sample_18"],
            summary["flatpak_yml"]["after_641_stratified_sample_18"],
        )
        for grp in ("before_cutover_2026_12_21", "after_cutover"):
            if summary["combined_per_pr"].get(grp) != exp_comb[grp]:
                errors.append(f"combined_per_pr.{grp} mismatch")

    if not summary.get("queries", {}).get("field_sources"):
        errors.append("queries.field_sources missing")

    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="tuna-os/installer")
    parser.add_argument("--verify-summary", help="Verify an existing summary JSON offline")
    parser.add_argument("--collect", action="store_true", help="Collect live data from GitHub API")
    parser.add_argument("--resample", action="store_true", help="Use dynamic stratified_sample instead of pinned 2026-12-29 run IDs")
    parser.add_argument("--git-dir", help="Optional bare/working clone of repo for git diffs")
    parser.add_argument("--out", help="Output JSON path when collecting")
    args = parser.parse_args(argv)

    if args.verify_summary:
        summary = json.loads(pathlib.Path(args.verify_summary).read_text(encoding="utf-8"))
        errs = verify_summary(summary)
        if errs:
            for err in errs:
                print(err, file=sys.stderr)
            return 1
        print("OK: summary verified")
        return 0

    if args.collect:
        with tempfile.TemporaryDirectory() as tmp:
            gdir = args.git_dir
            if not gdir:
                gdir = os.path.join(tmp, "repo.git")
                subprocess.run(
                    ["git", "clone", "--bare", "--filter=blob:none",
                     f"https://github.com/{args.repo}.git", gdir],
                    check=True,
                )
            data = collect_live(args.repo, git_dir=gdir, resample=args.resample)
        text = json.dumps(data, indent=2)
        if args.out:
            pathlib.Path(args.out).write_text(text + "\n", encoding="utf-8")
        else:
            print(text)
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
