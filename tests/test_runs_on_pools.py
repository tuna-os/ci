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
        # kvm-amd64 is on a spot-only trial (2026-12-24); every other pool
        # keeps the on-demand fallback.
        expected = "only" if name == "kvm-amd64" else "price-capacity-optimized"
        assert runner["spot"] == expected, name


def test_image_matches_architecture_and_kvm_is_x64():
    for name, runner in RUNNERS.items():
        arch = "arm64" if name.endswith("arm64") else "x64"
        assert runner["image"].endswith(arch), name
        if runner.get("nested-virt"):
            assert arch == "x64", name
