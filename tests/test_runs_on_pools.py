"""The org-wide AWS pools in .github/runs-on.yml stay inside decision 0004."""
import pathlib

import yaml

RUNNERS = yaml.safe_load(
    (pathlib.Path(__file__).resolve().parents[1] / ".github" / "runs-on.yml").read_text(encoding="utf-8")
)["runners"]


def test_every_pool_has_what_runson_requires():
    for name, runner in RUNNERS.items():
        assert runner["family"] and runner["image"], name


def test_sizes_stay_under_the_ceiling():
    """The spend ceiling in docs/runs-on-aws.md assumes 16 vCPUs at most, on spot."""
    for name, runner in RUNNERS.items():
        assert max(runner["cpu"]) <= 16, name
        # Cheapest only (James 2026-12-27, ci#187): wait for Spot.
        assert runner["spot"] == "only", name


def test_image_matches_architecture_and_kvm_is_x64():
    for name, runner in RUNNERS.items():
        arch = "arm64" if name.endswith("arm64") else "x64"
        assert runner["image"].endswith(arch), name
        if runner.get("nested-virt"):
            assert arch == "x64", name


def test_small_pool_cannot_get_a_tiny_machine():
    """ci#245: t3 and t3a have 2-vCPU sizes with 0.5, 1 and 2 GB of memory."""
    ram = RUNNERS["small-amd64"].get("ram")
    assert ram, "no ram set: any 2-vCPU size may be picked"
    assert min(ram) >= 4
