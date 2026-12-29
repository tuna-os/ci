#!/usr/bin/env python3
"""Reproducible collector and verifier for tuna-os/installer #627/#641 (#209).

Collects workflow runs and per-job timing for `e2e.yml` and `flatpak.yml`
via the GitHub REST API (honouring `GH_TOKEN`/`GITHUB_TOKEN` when set, or
falling back to public unauthenticated access) plus `git` diffs against `dev`
for `Flatpak gate` verification. Also supports `--verify-summary` to audit a
committed JSON summary offline.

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
        out = {
            "p50": pct(vals, 50),
            "p90": pct(vals, 90),
        }
        if with_mean:
            out["mean"] = round(statistics.mean(vals), 1) if vals else None
        out["min"] = round(min(vals), 1) if vals else None
        out["max"] = round(max(vals), 1) if vals else None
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


def parse_run_html_jobs(html):
    """Extract PR number, short head SHA, ran job names, and skipped job names."""
    pr_match = re.search(r"/tuna-os/installer/pull/(\d+)", html)
    sha_match = re.search(r"tuna-os/installer@([0-9a-f]{7,40})", html)
    ran, skipped = [], []
    for match in re.finditer(r"<streaming-graph-job.*?</streaming-graph-job>", html, re.S):
        block = match.group(0)
        name_match = re.search(r'data-target="streaming-graph-job\.name">\s*([^<\n]+)', block)
        if not name_match:
            continue
        name = name_match.group(1).strip()
        if "octicon-skip" in block or 'aria-label="skipped:' in block:
            skipped.append(name)
        else:
            ran.append(name)
    return {
        "pr": int(pr_match.group(1)) if pr_match else None,
        "short_sha": sha_match.group(1) if sha_match else None,
        "job_names": ran,
        "skipped_job_names": skipped,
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


def stratified_sample(runs, target=18):
    """Evenly spaced sample of non-cancelled pull_request runs ordered chronologically."""
    ordered = sorted(
        (r for r in runs if r.get("conclusion") != "cancelled"),
        key=lambda r: (r["created_at"], r["id"]),
    )
    if len(ordered) <= target:
        return ordered
    return [ordered[int(i * (len(ordered) - 1) / (target - 1))] for i in range(target)]


def git_changed_files(git_dir, base_ref, head_sha):
    """Return (merge_base, changed_files) against base_ref using --no-renames."""
    mb = subprocess.check_output(
        ["git", "-C", git_dir, "merge-base", base_ref, head_sha],
        text=True,
    ).strip()
    files = subprocess.check_output(
        ["git", "-C", git_dir, "diff", "--no-renames", "--name-only", mb, head_sha],
        text=True,
    ).splitlines()
    return mb, sorted(files)


def collect_live(repo, sample_n=18, git_dir=None):
    """Collect workflow runs, stratified job samples, and git gate evidence."""
    base_api = f"https://api.github.com/repos/{repo}/actions"
    e2e_runs = []
    flatpak_runs = []
    for wf, bucket in (("e2e.yml", e2e_runs), ("flatpak.yml", flatpak_runs)):
        for page in (1, 2):
            data = api_get_json(f"{base_api}/workflows/{wf}/runs?per_page=100&page={page}")
            bucket.extend(data.get("workflow_runs", []))

    def in_window_pr(runs, start, end):
        return [
            r for r in runs
            if r.get("event") == "pull_request" and start <= r.get("created_at", "") <= end
        ]

    e2e_after = in_window_pr(e2e_runs, CUTOVER_E2E, WINDOW_END)
    fp_after = in_window_pr(flatpak_runs, CUTOVER_FLATPAK, WINDOW_END)

    def fetch_sample(sample_runs):
        recs, jobs_all = [], []
        for run in sample_runs:
            jobs = api_get_json(f"{base_api}/runs/{run['id']}/jobs?per_page=100").get("jobs", [])
            rec, rjobs = summarize_run_jobs(run, jobs)
            recs.append(rec)
            jobs_all.extend(rjobs)
        return summarize_sample(recs, jobs_all)

    out = {
        "repo": repo,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "e2e_sample": fetch_sample(stratified_sample(e2e_after, sample_n)),
        "flatpak_sample": fetch_sample(stratified_sample(fp_after, sample_n)),
    }
    if git_dir:
        out["dev_tip"] = subprocess.check_output(
            ["git", "-C", git_dir, "rev-parse", "dev"], text=True
        ).strip()
    return out


def verify_summary(summary):
    """Verify aggregate numbers and gate/file invariants inside a saved summary JSON."""
    errors = []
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
            for stat_name, fn in (("p50", lambda v: pct(v, 50)),
                                  ("p90", lambda v: pct(v, 90)),
                                  ("max", lambda v: round(max(v), 1))):
                if stat_name in blk[sfield] and blk[sfield][stat_name] != fn(vals):
                    errors.append(
                        f"{wf}.{key}.{sfield}.{stat_name}: {blk[sfield][stat_name]} != {fn(vals)}"
                    )
        for run in runs:
            if "jobs" in run:
                recomputed, _ = summarize_run_jobs(run, run["jobs"])
                for check_key in ("jobs_ran", "job_min", "max_job_exec_min",
                                  "wall_created_to_end_min", "wall_first_start_to_end_min",
                                  "initial_queue_wait_min"):
                    if recomputed[check_key] != run[check_key]:
                        errors.append(
                            f"{wf}.{key} run {run['id']} {check_key}: {run[check_key]} != {recomputed[check_key]}"
                        )

    gate_runs = summary["flatpak_yml"]["after_641_gating_check_33_prs"]["runs"]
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
            if not run["builds_skipped"] and exp_first is None and "gate_investigation" not in run:
                errors.append(f"built gate run {rid} has no non-skipped path and no gate_investigation")
        if "job_names" in run and len(run["job_names"]) != run["jobs_ran"]:
            errors.append(f"gate run {rid} job_names len != jobs_ran")
        if "skipped_job_names" in run and len(run["skipped_job_names"]) != run["jobs_skipped"]:
            errors.append(f"gate run {rid} skipped_job_names len != jobs_skipped")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="tuna-os/installer")
    parser.add_argument("--verify-summary", help="Verify an existing summary JSON offline")
    parser.add_argument("--collect", action="store_true", help="Collect live data from GitHub API")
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
            data = collect_live(args.repo, git_dir=gdir)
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
