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


def gi(s):
    s = str(s)
    assert s.endswith("Gi"), s
    return float(s[:-2])


def quota():
    return next(d for d in load("resourcequota.yaml") if d["kind"] == "ResourceQuota")["spec"]["hard"]


def hooks():
    return load("hooks.yaml")[0]["data"]


def runner(name):
    v = load(name)[0]
    return v, next(c for c in v["template"]["spec"]["containers"] if c["name"] == "runner")


def test_quota():
    assert any(d["kind"] == "LimitRange" for d in load("resourcequota.yaml"))
    h = quota()
    assert cpu(h["requests.cpu"]) <= 26
    assert gi(h["requests.memory"]) <= 64


def test_quota_arithmetic_runner_plus_job_pod():
    """Quota must admit the concurrency it claims: runner pod + job pod per slot."""
    h = quota()
    job = yaml.safe_load(hooks()["job-pod-template.yaml"])["spec"]["containers"][0]
    assert job["name"] == "$job"
    jr = job["resources"]["requests"]
    total_slots = sum(SETS.values())
    for name in SETS:
        _, c = runner(name)
        rr = c["resources"]["requests"]
        assert cpu(rr["cpu"]) == 2 and gi(rr["memory"]) == 4
        per_cpu = cpu(rr["cpu"]) + cpu(jr["cpu"])
        per_mem = gi(rr["memory"]) + gi(jr["memory"])
    admitted = min(cpu(h["requests.cpu"]) // per_cpu, gi(h["requests.memory"]) // per_mem)
    assert admitted >= 1
    # Documented effective concurrency (resourcequota.yaml, README): 6.
    assert admitted == 6
    assert admitted <= total_slots


def test_storage_cap():
    h = quota()
    assert "requests.storage" in h and "persistentvolumeclaims" in h
    claims = []
    for name in SETS:
        v, _ = runner(name)
        claims.append(gi(v["containerMode"]["kubernetesModeWorkVolumeClaim"]["resources"]["requests"]["storage"]))
    pvcs = int(h["persistentvolumeclaims"])
    assert max(claims) * pvcs <= gi(h["requests.storage"])
    # ~160 GB free on scratch at 83%: stay well inside it.
    assert gi(h["requests.storage"]) <= 80


@pytest.mark.parametrize("name", SETS)
def test_fork_refusing_hook_wired(name):
    _, c = runner(name)
    env = {e["name"]: e["value"] for e in c["env"]}
    assert env["ACTIONS_RUNNER_HOOK_JOB_STARTED"] == "/opt/tuna-ci/job-started.sh"
    assert env["ACTIONS_RUNNER_CONTAINER_HOOK_TEMPLATE"] == "/opt/tuna-ci/job-pod-template.yaml"
    assert any(m["mountPath"] == "/opt/tuna-ci" for m in c["volumeMounts"])
    v = load(name)[0]
    assert any(x.get("configMap", {}).get("name") == "tuna-ci-hooks" for x in v["template"]["spec"]["volumes"])
    script = hooks()["job-started.sh"]
    assert "fork pull request" in script and "head.repo.full_name" in script


def test_storageclass_present():
    sc = load("storageclass.yaml")[0]
    assert sc["kind"] == "StorageClass" and sc["metadata"]["name"] == "tuna-ci-scratch"
