"""runner-bench.yml starts AWS machines, so only a person may start it."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/runner-bench.yml").read_text())
BENCH = WORKFLOW["jobs"]["bench"]


def test_only_a_manual_dispatch_on_main_starts_it():
    triggers = WORKFLOW.get("on", WORKFLOW.get(True))
    assert set(triggers) == {"workflow_dispatch"}
    assert BENCH["if"] == "github.ref == 'refs/heads/main'"


def test_every_aws_pool_is_benched_and_exists():
    pools = yaml.safe_load((ROOT / ".github/runs-on.yml").read_text())["runners"]
    benched = {r for r in BENCH["strategy"]["matrix"]["runner"] if not r.startswith("ubuntu-")}
    assert benched == set(pools)


def test_both_sides_use_the_same_image():
    pin = re.compile(r"quay\.io/fedora/fedora:\S+@sha256:[0-9a-f]{64}")
    images = {
        pin.search((ROOT / path).read_text()).group(0)
        for path in (".github/workflows/runner-bench.yml", "runners/bench/konflux.yaml")
    }
    assert len(images) == 1
