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
