"""konflux-rpm-bench.yml starts AWS machines and must publish nothing."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/konflux-rpm-bench.yml").read_text())
SCRIPT = (ROOT / "scripts/konflux-rpm-bench.sh").read_text()
BENCH = WORKFLOW["jobs"]["bench"]


def test_only_a_manual_dispatch_on_main_starts_it():
    triggers = WORKFLOW.get("on", WORKFLOW.get(True))
    assert set(triggers) == {"workflow_dispatch"}
    assert BENCH["if"] == "github.ref == 'refs/heads/main'"


def test_it_cannot_publish():
    assert WORKFLOW["permissions"] == {}
    assert BENCH["permissions"] == {"contents": "read"}
    assert "secrets." not in str(WORKFLOW)
    assert not re.search(r"\b(push|login)\b", SCRIPT)


def test_images_are_pinned_by_digest():
    images = re.findall(r"ghcr\.io/\S+", SCRIPT)
    assert images
    for image in images:
        assert re.search(r"@sha256:[0-9a-f]{64}$", image), image


def test_every_setup_builds_the_same_packages():
    step = next(s for s in BENCH["steps"] if s.get("name") == "Bench")
    packages = step["env"]["PACKAGES"].split()
    assert len(packages) == len(set(packages)) == 32
    assert "matrix" not in step["env"]["PACKAGES"]
