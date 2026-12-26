"""The Flatpak builder pull measurement (tuna-os/ci#177): report and guardrails."""
import importlib.util
import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("fpm", ROOT / "scripts" / "flatpak-pull-measure.py")
WORKFLOW = ROOT / ".github" / "workflows" / "flatpak-builder-pull-measure.yml"


def load():
    module = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(module)
    return module


def job(name, seconds, conclusion="success"):
    step = {"name": "Initialize containers", "conclusion": conclusion,
            "started_at": "2026-12-26T10:00:00Z", "completed_at": f"2026-12-26T10:{seconds // 60:02}:{seconds % 60:02}Z"}
    return {"name": name, "conclusion": conclusion, "steps": [step]}


def test_report_takes_medians_of_successful_pulls_only():
    jobs = [job("pull current 1", 100), job("pull current 2", 110), job("pull current 3", 1, "failure"),
            job("pull slim 1", 70)]
    data = load().build_report(jobs, {})
    assert data["pull"]["current"] == {"seconds": [100, 110], "median": 105}
    assert data["pull"]["slim"] == {"seconds": [70], "median": 70}


def test_report_lists_refs_the_build_downloaded_again():
    before = "org.gnome.Sdk/x86_64/51\taaa\norg.gnome.Platform/x86_64/51\tbbb"
    after = before.replace("aaa", "ccc") + "\norg.gnome.Sdk.Locale/x86_64/51\tddd"
    needs = {"build-check": {"result": "success", "outputs": {"before": before, "after": after}}}
    assert load().build_report([], needs)["downloaded_refs"] == [
        "org.gnome.Sdk.Locale/x86_64/51", "org.gnome.Sdk/x86_64/51"]


def test_missing_results_are_reported_as_unknown_not_empty():
    module = load()
    data = module.build_report([], {"build-check": {"result": "skipped", "outputs": {}}})
    assert data["downloaded_refs"] is None
    assert data["pull"] == {}
    assert "not measured" in module.markdown(data)


def test_workflow_is_manual_main_only_and_pinned():
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert doc[True] == {"workflow_dispatch": None}  # PyYAML reads `on` as True
    assert doc["permissions"] == {}
    for name, spec in doc["jobs"].items():
        assert "github.ref == 'refs/heads/main'" in spec["if"], name
        assert spec["timeout-minutes"] and "permissions" in spec, name
        for step in spec["steps"]:
            if "uses" in step:
                assert re.search(r"@[0-9a-f]{40}$", step["uses"]), step["uses"]
            assert "${{" not in step.get("run", ""), name
    writers = [n for n, s in doc["jobs"].items() if "write" in s["permissions"].values()]
    assert writers == ["build-slim"]
