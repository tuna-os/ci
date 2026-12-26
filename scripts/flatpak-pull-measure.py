#!/usr/bin/env python3
"""Report for .github/workflows/flatpak-builder-pull-measure.yml (tuna-os/ci#177).

Reads the run's jobs (JSON lines from the Actions jobs API) and the `needs`
context (env NEEDS), and writes <out>.json and <out>.md. Every expected value is
listed; one that was not measured is null in the JSON and "not measured" in the
Markdown.
"""
import argparse
import json
import os
import pathlib
import statistics
from datetime import datetime

# Step names in the workflow, plus the runner's own container pull step.
STEPS = ("Initialize containers", "Download missing build dependencies", "Build (production)")
IMAGES = ("current", "slim")
# The job outputs to report. The runner drops an empty one, and a skipped job has none.
OUTPUTS = ("current_ref", "slim_ref", "current_bytes", "slim_bytes", "archive_bytes",
           "cache_restore_seconds", "docker_load_seconds")
JOBS = ("build-slim", "pull", "build-check", "cache-save", "cache-load")


def seconds(step):
    start, end = (datetime.fromisoformat(step[k].replace("Z", "+00:00")) for k in ("started_at", "completed_at"))
    return int((end - start).total_seconds())


def changed_refs(before, after):
    """Refs that are new, or at a new commit, after the build."""
    if not before or not after:
        return None
    return sorted(line.split()[0] for line in set(after.splitlines()) - set(before.splitlines()))


def build_report(jobs, needs):
    outputs = {}
    for need in needs.values():
        outputs.update(need.get("outputs") or {})
    samples, check_steps = {}, dict.fromkeys(STEPS)
    for job in jobs:
        words = job["name"].split()
        for step in job.get("steps") or []:
            if step["name"] not in STEPS or step.get("conclusion") != "success":
                continue
            if words[0] == "pull" and step["name"] == STEPS[0]:
                samples.setdefault(words[1], []).append(seconds(step))
            elif job["name"] == "build-check":
                check_steps[step["name"]] = seconds(step)
    before, after = outputs.pop("before", None), outputs.pop("after", None)
    pull = dict.fromkeys(IMAGES)
    pull.update({k: {"seconds": sorted(v), "median": statistics.median(v)} for k, v in samples.items()})
    # A failed or skipped build may not have asked for every ref it needs.
    built = check_steps["Build (production)"] is not None
    return {
        "results": {name: needs.get(name, {}).get("result") for name in JOBS},
        "pull": pull,
        "build_check_seconds": check_steps,
        "downloaded_refs": changed_refs(before, after) if built else None,
        "outputs": {name: outputs.get(name) for name in OUTPUTS},
    }


def markdown(data):
    def shown(value):
        return "not measured" if value is None else value

    lines = ["# Flatpak builder pull measurement", "", "## Initialize containers, seconds", ""]
    lines += [f"- {k}: median {v['median']}, samples {v['seconds']}" if v else f"- {k}: {shown(v)}"
              for k, v in data["pull"].items()]
    lines += ["", "## Build check in the slim image, seconds", ""]
    lines += [f"- {name}: {shown(value)}" for name, value in data["build_check_seconds"].items()]
    refs = data["downloaded_refs"]
    lines += ["", "## Refs downloaded or updated by the build", ""]
    lines += ["not measured"] if refs is None else [f"- {ref}" for ref in refs] or ["none"]
    lines += ["", "## Sizes (bytes) and cache timings (seconds)", ""]
    lines += [f"- {k}: {shown(v)}" for k, v in data["outputs"].items()]
    lines += ["", "## Job results", ""]
    lines += [f"- {k}: {shown(v)}" for k, v in data["results"].items()]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", required=True, help="file with one job object per line")
    parser.add_argument("--out", required=True, help="output path without extension")
    args = parser.parse_args()
    jobs = [json.loads(line) for line in pathlib.Path(args.jobs).read_text().splitlines() if line]
    data = build_report(jobs, json.loads(os.environ.get("NEEDS") or "{}"))
    pathlib.Path(f"{args.out}.json").write_text(json.dumps(data, indent=2) + "\n")
    pathlib.Path(f"{args.out}.md").write_text(markdown(data))


if __name__ == "__main__":
    main()
