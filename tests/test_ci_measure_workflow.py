"""ci-measure.yml appends only the plain weekly series to ci-measure-data."""
import pathlib
import re

import yaml

WORKFLOW = yaml.safe_load(
    (pathlib.Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci-measure.yml")
    .read_text(encoding="utf-8")
)
STEPS = WORKFLOW["jobs"]["ci-measure"]["steps"]
APPEND = next(s for s in STEPS if s.get("name", "").startswith("Append to ci-measure-data"))
DISPATCH_INPUTS = WORKFLOW[True]["workflow_dispatch"]["inputs"]  # PyYAML reads `on:` as True


def _empty_checks(condition):
    return set(re.findall(r"inputs\.(\w+) == ''", condition))


def test_append_requires_every_scope_input_empty():
    """A dispatch that changes the window, repos, cap, budget or filters is not the weekly series.

    `until` alone makes a dated window (measure.py window_days), and a budget_minutes
    run can finish complete, so each would otherwise write summaries/<today>.json
    and make the Monday run fail with 'refusing to overwrite'.
    """
    scope = {"since", "until", "max_runs_per_day", "repos", "workflow_path", "event", "budget_minutes"}
    assert scope <= set(DISPATCH_INPUTS)
    assert scope <= _empty_checks(APPEND["if"]), scope - _empty_checks(APPEND["if"])


def test_append_allows_only_default_days():
    assert DISPATCH_INPUTS["days"]["default"] == "7"
    assert "(inputs.days == '' || inputs.days == '7')" in APPEND["if"]


def test_append_still_requires_main_and_a_complete_result():
    cond = APPEND["if"]
    assert "github.ref == 'refs/heads/main'" in cond
    assert "steps.measure.outputs.partial != 'true'" in cond


POST = WORKFLOW["jobs"]["post-summary"]
UPLOAD = next(s for s in STEPS if str(s.get("uses", "")).startswith("actions/upload-artifact@"))


def test_post_summary_permissions_are_issues_write_only():
    assert WORKFLOW["permissions"] == {}
    assert POST["permissions"] == {"issues": "write"}


def test_post_summary_runs_only_for_complete_plain_weekly_main_run():
    cond = POST["if"]
    assert POST["needs"] == "ci-measure"
    assert "github.ref == 'refs/heads/main'" in cond
    assert "needs.ci-measure.result == 'success'" in cond
    assert "needs.ci-measure.outputs.partial != 'true'" in cond
    assert "(inputs.days == '' || inputs.days == '7')" in cond
    scope = {"since", "until", "max_runs_per_day", "repos", "workflow_path", "event", "budget_minutes"}
    assert scope <= _empty_checks(cond), scope - _empty_checks(cond)
    assert WORKFLOW["jobs"]["ci-measure"]["outputs"]["partial"] == "${{ steps.measure.outputs.partial }}"


def test_post_summary_has_no_checkout():
    assert not any(str(s.get("uses", "")).startswith("actions/checkout@") for s in POST["steps"])


def test_upload_includes_markdown_summary():
    assert "measure-summary.md" in UPLOAD["with"]["path"].split()


def test_every_action_is_pinned_to_a_full_sha():
    uses = [s["uses"] for job in WORKFLOW["jobs"].values() for s in job["steps"] if "uses" in s]
    assert uses
    for u in uses:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", u), u
