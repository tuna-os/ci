#!/usr/bin/env python3
"""Before/after for the escape-hatch artifact-polling removal (ci#231).

Read-only. Measures the runs of every workflow that calls
windows-e2e-hosted.yml, 7 days each side of the tuna-os/escape-hatch#361
merge, plus the 2026-12-29 scheduled matrix run on its own. Lists failed
artifact handoff steps in the later runs for a person to read.
Requires `gh` authenticated; one jobs request per run.
"""
import importlib.util
import json
import pathlib
import re
import sys

spec = importlib.util.spec_from_file_location(
    "measure", pathlib.Path(__file__).with_name("measure.py"))
measure = importlib.util.module_from_spec(spec)
spec.loader.exec_module(measure)

REPO = "repos/tuna-os/escape-hatch/actions"
CALLERS = ("catalog-intake catalog-intake-candidate windows-e2e-gui windows-e2e-kvm "
           "windows-e2e-matrix windows-e2e-msix windows-e2e-nightly "
           "windows-e2e-own-kernel windows-e2e-stage1 windows-release").split()
WINDOWS = {  # name: (created range, days)
    "before": ("2026-12-15T04:04:00Z..2026-12-22T04:03:59Z", 7),
    "after": ("2026-12-22T04:04:00Z..2026-12-29T04:03:59Z", 7),
    "matrix 2026-12-29 (scheduled)": ("2026-12-29", 1),
}
HANDOFF_RE = re.compile(
    r"^(Download (wootc\.exe|the native|the MSIX)|Hand the MSIX|Check the native package"
    r"|Refuse a native run|Stage the native setup and preview installers"
    r"|Run actions/(up|down)load-artifact)")


def summarize(runs, days):
    """Figures for [(run, jobs)], jobs from every attempt.

    Job-minutes count each execution once. Jobs per run and wall time use
    the first attempt, so a later rerun does not stretch them.
    """
    minutes, ran_all, counts, walls = 0.0, [], [], []
    for run, jobs in runs:
        once = {(j["name"], j.get("started_at"), j.get("completed_at")): j for j in jobs}
        rec, ran = measure.run_record(run, list(once.values()))
        minutes += rec["runner_min"]
        ran_all += ran
        first, _ = measure.run_record(run, [j for j in jobs if j.get("run_attempt", 1) == 1])
        if first["jobs"]:
            counts.append(first["jobs"])
            walls.append(first["wall_min"])
    failed = sum(r.get("conclusion") in ("failure", "timed_out", "startup_failure")
                 for r, _ in runs)
    decided = failed + sum(r.get("conclusion") == "success" for r, _ in runs)
    series = measure.concurrency_series(ran_all)
    return {"runs": len(runs), "job_min_per_day": round(minutes / days, 1),
            "jobs_per_run": round(sum(counts) / len(counts), 1) if counts else None,
            "peak_jobs": max((x["peak"] for x in series), default=0),
            "wall_min_p50": measure.pct(walls, 50), "wall_min_p90": measure.pct(walls, 90),
            "failed": failed, "decided": decided}


def handoff_failures(run, jobs):
    broken = {j.get("run_attempt", 1) for j in jobs if j.get("conclusion") == "failure"
              and re.search(r"native-(shell|engine|installer)$", j["name"])}
    return [{"url": run.get("html_url"), "job": j["name"], "step": s["name"],
             "producer_failed": j.get("run_attempt", 1) in broken}
            for j in jobs for s in j.get("steps") or []
            if s.get("conclusion") == "failure" and HANDOFF_RE.search(s["name"])]


def collect(workflow, created, event=None):
    query = f"{REPO}/workflows/{workflow}.yml/runs?status=completed&created={created}&per_page=100"
    if event:
        query += f"&event={event}"
    out = []
    for page in measure.gh(query):
        for run in page.get("workflow_runs", []):
            pages = measure.gh(f"{REPO}/runs/{run['id']}/jobs?filter=all&per_page=100")
            out.append((run, [j for p in pages for j in p.get("jobs", [])]))
    return out


def main():
    rows, handoff = [], []
    for name, (created, days) in WINDOWS.items():
        if name.startswith("matrix"):
            found = {"windows-e2e-matrix": collect("windows-e2e-matrix", created, "schedule")}
        else:
            found = {w: collect(w, created) for w in CALLERS}
            found["all callers"] = [x for runs in found.values() for x in runs]
        rows += [{"window": name, "workflow": w, **summarize(runs, days)}
                 for w, runs in found.items() if runs]
        if name != "before":
            for w, runs in found.items():
                if w != "all callers":
                    handoff += [h for run, jobs in runs for h in handoff_failures(run, jobs)]
    result = {"partial": bool(measure.READ_ERRORS), "read_errors": measure.READ_ERRORS,
              "rows": rows, "handoff_failures": handoff}
    pathlib.Path("needs-measure.json").write_text(json.dumps(result, indent=2) + "\n")
    keys = list(rows[0]) if rows else []
    lines = [f"Partial: {'yes' if result['partial'] else 'no'}", "",
             "| " + " | ".join(keys) + " |", "|---" * len(keys) + "|"]
    lines += ["| " + " | ".join(str(r[k]) for k in keys) + " |" for r in rows]
    lines += ["", f"Failed artifact handoff steps after the merge: {len(handoff)}"]
    lines += [f"- {h['url']} `{h['job']}` / `{h['step']}` "
              f"(producer failed: {h['producer_failed']})" for h in handoff]
    pathlib.Path("needs-measure.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 2 if result["partial"] else 0


if __name__ == "__main__":
    sys.exit(main())
