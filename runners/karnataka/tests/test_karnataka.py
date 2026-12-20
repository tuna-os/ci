"""Validate karnataka ARC manifests (ci#93). No cluster required.

Run: python3 -m pytest runners/karnataka/tests   (needs PyYAML, pytest)
"""
import os, re
import pytest
import yaml

D = os.path.join(os.path.dirname(__file__), "..")
SETS = {"values-tuna-ci-24.04.yaml": 8, "values-tuna-ci-26.04.yaml": 4}
DIGEST = re.compile(r"@sha256:([0-9a-f]{64}|REPLACE_BEFORE_APPLY)$")


def load(name):
    with open(os.path.join(D, name)) as f:
        return list(yaml.safe_load_all(f))


def walk(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield k, v
            yield from walk(v)
    elif isinstance(o, list):
        for i in o:
            yield from walk(i)


@pytest.mark.parametrize("name,maxr", SETS.items())
def test_scale_set(name, maxr):
    v = load(name)[0]
    assert v["containerMode"]["type"] == "kubernetes"
    assert v["maxRunners"] == maxr
    assert v["minRunners"] == 0
    assert v["runnerGroup"] == "tuna-desktop-karnataka"
    assert isinstance(v["githubConfigSecret"], str)
    for k, val in walk(v):
        assert not (k == "privileged" and val), "privileged set"
    for c in v["template"]["spec"]["containers"]:
        assert DIGEST.search(c["image"]), c["image"]


def cpu(s):
    s = str(s)
    return int(s[:-1]) / 1000 if s.endswith("m") else float(s)


def test_quota():
    q = next(d for d in load("resourcequota.yaml") if d["kind"] == "ResourceQuota")
    assert cpu(q["spec"]["hard"]["requests.cpu"]) <= 26
    assert any(d["kind"] == "LimitRange" for d in load("resourcequota.yaml"))
