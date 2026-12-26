"""The Flatpak builder pull measurement (tuna-os/ci#177): report and guardrails."""
import importlib.util
import pathlib
import re

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("fpm", ROOT / "scripts" / "flatpak-pull-measure.py")
WORKFLOW = ROOT / ".github" / "workflows" / "flatpak-builder-pull-measure.yml"


def load():
    module = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(module)
    return module


IMAGES = ("current", "slim")
STEPS = ("Initialize containers", "Download missing build dependencies", "Build (production)")
OUTPUTS = ("current_ref", "slim_ref", "current_bytes", "slim_bytes", "archive_bytes",
           "cache_restore_seconds", "docker_load_seconds")
JOBS = ("build-slim", "pull", "build-check", "cache-save", "cache-load")


def step(name, seconds, conclusion="success"):
    return {"name": name, "conclusion": conclusion, "started_at": "2026-12-26T10:00:00Z",
            "completed_at": f"2026-12-26T10:{seconds // 60:02}:{seconds % 60:02}Z"}


def job(name, seconds, conclusion="success"):
    return {"name": name, "conclusion": conclusion, "steps": [step("Initialize containers", seconds, conclusion)]}


def build_check(*steps):
    return {"name": "build-check", "steps": list(steps)}


def section(markdown, title):
    """The non-empty lines under the heading that starts with `title`."""
    body = markdown.split(f"\n## {title}")[1].split("\n## ")[0]
    return [line for line in body.splitlines()[1:] if line]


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
    jobs = [build_check(step("Build (production)", 300))]
    assert load().build_report(jobs, needs)["downloaded_refs"] == [
        "org.gnome.Sdk.Locale/x86_64/51", "org.gnome.Sdk/x86_64/51"]


def test_nothing_measured_is_null_and_said_for_every_value():
    module = load()
    data = module.build_report([], {"build-check": {"result": "skipped", "outputs": {}}})
    assert data["pull"] == dict.fromkeys(IMAGES)
    assert data["build_check_seconds"] == dict.fromkeys(STEPS)
    assert data["downloaded_refs"] is None
    assert data["outputs"] == dict.fromkeys(OUTPUTS)
    assert data["results"] == {**dict.fromkeys(JOBS), "build-check": "skipped"}
    markdown = module.markdown(data)
    assert section(markdown, "Initialize containers") == [f"- {k}: not measured" for k in IMAGES]
    assert section(markdown, "Build check") == [f"- {k}: not measured" for k in STEPS]
    assert section(markdown, "Refs downloaded") == ["not measured"]
    assert section(markdown, "Sizes") == [f"- {k}: not measured" for k in OUTPUTS]
    assert section(markdown, "Job results") == [
        f"- {k}: {'skipped' if k == 'build-check' else 'not measured'}" for k in JOBS]


@pytest.mark.parametrize("failed", ["Download missing build dependencies", "Build (production)"])
def test_partly_failed_run_keeps_what_was_measured_and_names_the_rest(failed):
    module = load()
    refs = "org.gnome.Sdk/x86_64/51\taaa"
    steps = [step("Initialize containers", 60)]
    if failed == "Build (production)":
        steps.append(step("Download missing build dependencies", 20))
    steps.append(step(failed, 5, "failure"))
    needs = {
        "build-slim": {"result": "success", "outputs": {"current_ref": "c", "slim_ref": "s",
                                                        "current_bytes": "2", "slim_bytes": "1"}},
        "build-check": {"result": "failure", "outputs": {"before": refs, "after": refs}},
        "cache-save": {"result": "failure", "outputs": {}},
        "cache-load": {"result": "skipped", "outputs": {}},
    }
    data = module.build_report([job("pull current 1", 100), job("pull slim 1", 9, "failure"),
                                build_check(*steps)], needs)
    downloaded = 20 if failed == "Build (production)" else None
    assert data["pull"] == {"current": {"seconds": [100], "median": 100}, "slim": None}
    assert data["build_check_seconds"] == dict(zip(STEPS, (60, downloaded, None)))
    assert data["downloaded_refs"] is None
    missing = OUTPUTS[4:]
    assert [data["outputs"][k] for k in missing] == [None] * len(missing)
    markdown = module.markdown(data)
    assert section(markdown, "Initialize containers") == [
        "- current: median 100, samples [100]", "- slim: not measured"]
    assert section(markdown, "Build check") == [
        f"- {k}: {'not measured' if v is None else v}" for k, v in data["build_check_seconds"].items()]
    assert section(markdown, "Refs downloaded") == ["not measured"]
    assert section(markdown, "Sizes")[2:] == [
        "- current_bytes: 2", "- slim_bytes: 1", *(f"- {k}: not measured" for k in missing)]


def test_successful_build_with_unchanged_refs_downloaded_none():
    module = load()
    needs = {"build-check": {"result": "success", "outputs": {"before": "a\t1", "after": "a\t1"}}}
    data = module.build_report([build_check(step("Build (production)", 300))], needs)
    assert section(module.markdown(data), "Refs downloaded") == ["none"]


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
