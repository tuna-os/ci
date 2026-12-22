"""The one-machine BuildStream trial starts an AWS machine and publishes nothing."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/bst-one-machine.yml").read_text())
TEKTON = yaml.safe_load((ROOT / "runners/bench/bst-one-machine.yaml").read_text())
SCRIPT = (ROOT / "scripts/bst-one-machine.sh").read_text()
BUILD = WORKFLOW["jobs"]["build"]


def test_only_a_manual_dispatch_on_main_starts_it():
    triggers = WORKFLOW.get("on", WORKFLOW.get(True))
    assert set(triggers) == {"workflow_dispatch"}
    assert BUILD["if"] == "github.ref == 'refs/heads/main'"


def test_it_cannot_publish():
    assert WORKFLOW["permissions"] == {}
    assert BUILD["permissions"] == {"contents": "read"}
    assert "secrets." not in str(WORKFLOW)
    assert not re.search(r"\b(push|login)\b", SCRIPT)


def test_both_sides_use_the_same_pinned_image():
    pin = re.compile(r"registry\.gitlab\.com/\S+/bst2@sha256:[0-9a-f]{64}")
    step = next(s for s in BUILD["steps"] if s.get("name") == "Build")
    aws = pin.fullmatch(step["env"]["IMAGE"])
    images = {
        s["image"]
        for t in TEKTON["spec"]["pipelineSpec"]["tasks"]
        for s in t["taskSpec"]["steps"]
    }
    assert aws and images == {aws.group(0)}
