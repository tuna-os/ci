"""The konflux-measure.yml workflow is dispatch-only, read-only and SHA-pinned."""
import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
KONFLUX_MEASURE = "konflux-measure.yml"


def load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def test_konflux_measure_is_dispatch_only_with_read_only_job():
    doc = load(KONFLUX_MEASURE)
    assert set(doc[True]) == {"workflow_dispatch"}
    assert doc["permissions"] == {}
    job = doc["jobs"]["measure"]
    assert job["permissions"] == {"checks": "read", "contents": "read"}
    assert job["timeout-minutes"] <= 30
    assert {i for i in doc[True]["workflow_dispatch"]["inputs"]} >= {
        "since", "until", "split"}


def test_new_workflows_are_pinned_and_keep_event_data_out_of_run():
    """Workflow-lint for files added with the PaC measurement.

    Third-party actions must be full-SHA pinned; workflow_dispatch event
    data reaches shell only through env; no secret besides github.token.
    """
    doc = load(KONFLUX_MEASURE)
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            uses = step.get("uses")
            if uses:
                assert re.search(r"@[0-9a-f]{40}$", uses), uses
            run = step.get("run", "")
            assert "${{" not in run, run
            for value in step.get("env", {}).values():
                assert "secrets." not in str(value), value
    raw = (WORKFLOWS / KONFLUX_MEASURE).read_text(encoding="utf-8")
    assert "pull_request_target" not in raw
    assert "workflow_run" not in raw
    assert "github.token" in raw


def test_cap_inputs_are_optional_and_reach_the_script_through_env():
    doc = load(KONFLUX_MEASURE)
    inputs = doc[True]["workflow_dispatch"]["inputs"]
    for name in ("max_commits_per_repo", "max_api_calls", "repos", "time_budget_min"):
        assert not inputs[name].get("required"), name
    step = next(s for s in doc["jobs"]["measure"]["steps"] if "run" in s)
    assert step["env"]["MAX_COMMITS_PER_REPO"] == "${{ inputs.max_commits_per_repo }}"
    assert step["env"]["MAX_API_CALLS"] == "${{ inputs.max_api_calls }}"
    assert step["env"]["REPOS"] == "${{ inputs.repos }}"
    assert step["env"]["TIME_BUDGET_MIN"] == "${{ inputs.time_budget_min }}"
    run = step["run"]
    assert '[ -n "$REPOS" ] && args+=(--repos "$REPOS")' in run
    assert '[ -n "$TIME_BUDGET_MIN" ] && args+=(--time-budget-min "$TIME_BUDGET_MIN")' in run
    assert '[ -n "$MAX_COMMITS_PER_REPO" ] && args+=(--max-commits-per-repo "$MAX_COMMITS_PER_REPO")' in run
    assert '[ -n "$MAX_API_CALLS" ] && args+=(--max-api-calls "$MAX_API_CALLS")' in run


def test_partial_warning_reports_repos_not_attempted():
    doc = load(KONFLUX_MEASURE)
    step = next(s for s in doc["jobs"]["measure"]["steps"] if "run" in s)
    assert "not_attempted" in step["run"]
    assert "${{" not in step["run"]
