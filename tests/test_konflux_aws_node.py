"""When the Konflux AWS machine is started, used and given up."""
import datetime as dt
import importlib.util
import pathlib

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("node", ROOT / "scripts/konflux-aws-node.py")
node = importlib.util.module_from_spec(spec)
spec.loader.exec_module(node)
NOW = dt.datetime(2026, 12, 22, 18, 0, tzinfo=dt.timezone.utc)
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/konflux-aws-node.yml").read_text())


def ago(minutes):
    return (NOW - dt.timedelta(minutes=minutes)).isoformat()


def up(age, ready=True):
    return {"ready": ready, "age": age}


@pytest.mark.parametrize("pending,machine,queue,state,enabled,step", [
    (384, None, False, {}, True, "start"),
    (59, None, False, {}, True, "wait"),
    (384, None, False, {}, False, "wait"),                                    # switched off
    (384, None, False, {"started": ago(5)}, True, "wait"),                    # still booting
    (384, None, False, {"started": ago(30), "starts": [ago(30)]}, True, "start"),   # never came
    (384, None, False, {"started": ago(20), "seen": True}, True, "start"),    # came and was reclaimed
    (384, None, False, {"starts": [ago(300), ago(200), ago(100)]}, True, "wait"),   # enough for a day
    (384, None, False, {"starts": [ago(2000), ago(1900), ago(1800)]}, True, "start"),
    (384, up(1, ready=False), False, {}, True, "wait"),
    (384, up(2), False, {}, True, "open"),
    (384, up(9), True, {}, True, "wait"),
    (0, up(60), True, {}, True, "close"),
    (384, up(170), True, {}, True, "close"),
    (384, up(171), False, {}, True, "wait"),                                  # not opened again
    (384, up(60), True, {}, False, "close"),                                  # credit limit reached
    (384, up(60, ready=False), True, {}, True, "remove"),                     # AWS took it back
    (384, None, True, {}, True, "remove"),
    (0, None, False, {}, True, "wait"),
])
def test_step(pending, machine, queue, state, enabled, step):
    assert node.decide(pending, machine, queue, state, enabled, NOW) == step


def test_a_build_started_last_can_still_finish():
    limit = WORKFLOW["jobs"]["node"]["timeout-minutes"]
    assert node.LAST_START + 60 <= limit


def test_only_a_person_or_the_script_on_main_can_start_it():
    assert list(WORKFLOW[True]) == ["workflow_dispatch"]
    job = WORKFLOW["jobs"]["node"]
    assert job["if"] == "github.ref == 'refs/heads/main'"
    assert job["environment"] == node.ENVIRONMENT


def test_secrets_never_reach_a_command_line(monkeypatch):
    seen = []
    monkeypatch.setattr(node, "busy", lambda: False)
    monkeypatch.setattr(node, "tailscale_key", lambda config: "ts-value")
    monkeypatch.setattr(node, "run", lambda *a, data=None: seen.append((a, data)) or "k3s-value\n")
    assert node.start({"k3s_server": "https://server-value"})
    assert not any("-value" in word for command, _ in seen for word in command)
    assert {data for _, data in seen if data} == {"ts-value", "k3s-value", "https://server-value"}


def test_a_running_machine_is_not_doubled(monkeypatch):
    monkeypatch.setattr(node, "busy", lambda: True)
    monkeypatch.setattr(node, "tailscale_key", lambda config: pytest.fail("made a key"))
    assert node.start({}) is False
