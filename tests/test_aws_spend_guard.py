import datetime as dt, importlib.util, json, pathlib
import pytest, yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
_s = importlib.util.spec_from_file_location(
    "guard", ROOT / "scripts" / "aws-spend-guard.py")
g = importlib.util.module_from_spec(_s)
_s.loader.exec_module(g)

NOW = dt.datetime(2027, 1, 10, 12, tzinfo=g.UTC)
CFG = {"org": "o", "credit_usd": 1000, "stop_percent": 85,
       "must_last_until": "2027-06-22", "credits_expire": "2027-12-21",
       "fixed_usd_per_day": 0, "monthly_budget_usd": 1e6}


def state(spent=0.0, days_ago=30, last_min=10, **days):
    s = g.new_state(spent, NOW - dt.timedelta(days=days_ago))
    s["last_check"] = (NOW - dt.timedelta(minutes=last_min)).isoformat()
    s["days"] = {k.replace("d", "2027-01-"): v for k, v in days.items()}
    return s


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = {"sent": [], "deleted": [], "machines": {"a": [0.5]},
         "vars": {"a": [{"name": "SW", "value": "runs-on"}], "b": []}}
    monkeypatch.setattr(g, "STATE", tmp_path / "s" / "state.json")
    monkeypatch.setattr(g, "list_repos", lambda org: ["a", "b"])
    def live(org, repo):
        v = w["machines"].get(repo, [])
        if isinstance(v, Exception):
            raise v
        return v
    monkeypatch.setattr(g, "live_machines", live)
    monkeypatch.setattr(g, "switches", lambda org, r: w["vars"][r])
    monkeypatch.setattr(g, "gh", lambda *a: w["deleted"].append(a) or "")
    monkeypatch.setattr(
        g, "notify", lambda t, m, urgent=False: w["sent"].append((t, m)))
    return w


def test_every_pool_has_a_price():
    pools = yaml.safe_load((ROOT / ".github/runs-on.yml").read_text())
    assert set(pools["runners"]) == set(g.RATES)


def test_price_of_a_machine():
    assert g.rate(["runs-on=1/runner=kvm-amd64"]) == 0.30
    assert g.rate(["runs-on=1-0/runner=bst-amd64/family=m6id"]) == g.OTHER_RATE
    assert g.rate(["runs-on=1/runner=new"]) == g.OTHER_RATE
    assert g.rate([]) == g.OTHER_RATE


def test_what_counts_as_a_switch():
    assert g.is_switch("runs-on") and g.is_switch("runner=kvm-amd64")
    assert g.is_switch("runs-on=1/runner=x")
    assert not g.is_switch("ubuntu-latest") and not g.is_switch("true")


def test_adds_time_times_price():
    s = state(100, last_min=15)
    g.add_spend(s, NOW, 2.0, 24)
    assert g.spent(s) == pytest.approx(100 + 0.25 * 3)


def test_a_gap_is_charged_at_the_usual_pace():
    s = state(0, last_min=24 * 60, d08=240.0)
    before = g.pace(s, NOW)
    assert g.add_spend(s, NOW, 0.0, 0) == pytest.approx(before)


def test_one_expensive_hour_is_not_a_daily_pace():
    s = state(0, days_ago=0.05, d10=5.0)
    assert g.pace(s, NOW) == pytest.approx(5.0)


def test_warns_when_credits_end_too_early():
    r = g.judge(CFG, state(0, **{f"d{d:02d}": 10.0 for d in range(3, 11)}), NOW)
    assert r["stop"] is None and "before 2027-06-22" in r["warn"]


def test_no_warning_at_a_pace_that_lasts():
    r = g.judge(CFG, state(0, **{f"d{d:02d}": 2.0 for d in range(3, 11)}), NOW)
    assert r["stop"] is None and r["warn"] is None


def test_warning_is_sent_once_a_day(world):
    s = state(0, **{f"d{d:02d}": 10.0 for d in range(3, 11)})
    g.check(CFG, s, NOW)
    g.check(CFG, s, NOW + dt.timedelta(minutes=10))
    assert [t for t, _ in world["sent"]] == ["AWS credits will not last"]
    g.check(CFG, s, NOW + dt.timedelta(days=1))
    assert len(world["sent"]) == 2
    assert not world["deleted"]


def test_stop_deletes_switches_and_remembers_them(world):
    s = state(850)
    ok, r = g.check(CFG, s, NOW)
    assert ok and r["stop"]
    assert world["deleted"] == [("-X", "DELETE",
                                 "repos/o/a/actions/variables/SW")]
    assert s["removed"] == [{"repo": "a", "name": "SW", "value": "runs-on"}]
    assert json.loads(g.STATE.read_text())["removed"] == s["removed"]
    assert world["sent"][0][0] == "AWS runners are OFF"


def test_stops_before_the_credits_expire(world):
    late = dt.datetime(2027, 12, 18, 1, tzinfo=g.UTC)
    s = g.new_state(1, late - dt.timedelta(minutes=10))
    assert "expire" in g.check(CFG, s, late)[1]["stop"]
    assert world["deleted"]


def test_failed_delete_is_reported_and_fails(world, monkeypatch):
    def boom(*a):
        raise g.GhError("403")
    monkeypatch.setattr(g, "gh", boom)
    ok, _ = g.check(CFG, state(900), NOW)
    assert not ok and "FAILED for: a" in world["sent"][0][1]


def test_dry_run_changes_nothing(world):
    g.check(CFG, state(900), NOW, dry=True)
    assert not world["deleted"] and not world["sent"]
    assert not g.STATE.exists()


def test_unreadable_repo_keeps_its_last_price_and_alerts(world):
    world["machines"]["a"] = g.GhError("502")
    s = state(0, last_min=6)
    s["prices"] = {"a": 5.0}
    for i in range(3):
        ok, _ = g.check(CFG, s, NOW + dt.timedelta(minutes=6 * i))
        assert not ok
    assert g.spent(s) == pytest.approx(5.0 * 0.1 * 3)
    assert [t for t, _ in world["sent"]] == [
        "AWS spend guard cannot see everything"]


def test_missing_state_never_starts_from_zero(world, monkeypatch, tmp_path):
    c = tmp_path / "c.json"
    c.write_text(json.dumps(CFG))
    monkeypatch.setattr(g, "CONFIG", c)
    with pytest.raises(SystemExit):
        g.main([])
    assert world["sent"][0][0] == "AWS spend guard is broken"
    assert not g.STATE.exists()


def test_init_does_not_overwrite(world):
    g.main(["--init", "20"])
    with pytest.raises(SystemExit):
        g.main(["--init", "0"])
    assert json.loads(g.STATE.read_text())["spent_before"] == 20


def test_resume_puts_switches_back(world):
    s = state(0)
    s["removed"] = [{"repo": "a", "name": "SW", "value": "runs-on"}]
    g.resume(CFG, s)
    assert world["deleted"][0][:3] == ("-X", "POST",
                                       "repos/o/a/actions/variables")
    assert s["removed"] == []


def test_example_config_has_every_key():
    ex = json.loads((ROOT / "aws/spend-guard/config.example.json").read_text())
    assert set(ex) == set(CFG)


def test_missing_gh_is_a_failed_read(monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(g.GhError):
        g.gh("user")


def test_repo_list_failure_keeps_counting(world, monkeypatch):
    def boom(org):
        raise g.GhError("502")
    monkeypatch.setattr(g, "list_repos", boom)
    s = state(0, last_min=6)
    s["prices"] = {"a": 5.0}
    assert not g.check(CFG, s, NOW)[0]
    assert g.spent(s) == pytest.approx(0.5)


def test_a_crash_while_stopping_sends_an_alert(world, monkeypatch, tmp_path):
    c = tmp_path / "c.json"
    c.write_text(json.dumps(CFG))
    monkeypatch.setattr(g, "CONFIG", c)
    g.write_state(g.new_state(900, dt.datetime.now(g.UTC)))
    def boom(cfg, st, save):
        raise g.GhError("502")
    monkeypatch.setattr(g, "turn_off", boom)
    for _ in range(2):
        with pytest.raises(g.GhError):
            g.main([])
    assert [t for t, _ in world["sent"]] == ["AWS spend guard failed"]


@pytest.mark.parametrize("today", [0.0, 1e-12, 1e9])
def test_over_the_level_stops_at_any_pace(today):
    assert g.judge(CFG, state(900, d10=today), NOW)["stop"]


def month(state_, budget, now=NOW):
    return g.judge_month({**CFG, "monthly_budget_usd": budget}, state_, now)


def test_month_forecast_is_spent_plus_pace_times_days_left():
    s = state(0, **{f"d{d:02d}": 10.0 for d in range(1, 11)})
    s["days"]["2026-12-31"] = 500.0  # last month does not count
    m = month(s, 1000)
    assert m["spent"] == 100
    assert m["forecast"] == pytest.approx(100 + g.pace(s, NOW) * 21.5)
    assert m["warn"] is None and m["over"] is None


def test_month_heading_over_and_over():
    s = state(0, **{f"d{d:02d}": 10.0 for d in range(1, 11)})
    assert "heading for" in month(s, 200)["warn"]
    m = month(s, 90)
    assert "over budget" in m["over"] and m["warn"] is None


def test_month_ends_in_december_too():
    now = dt.datetime(2026, 12, 31, 12, tzinfo=g.UTC)
    s = g.new_state(20, now - dt.timedelta(days=2))
    s["days"] = {"2026-12-31": 30.0}
    m = month(s, 1000, now)
    assert m["spent"] == 50  # the starting sum belongs to the first month
    assert m["forecast"] == pytest.approx(50 + g.pace(s, now) / 2)


def test_month_alerts_repeat_slowly_and_turn_nothing_off(world):
    s = state(0, **{f"d{d:02d}": 1.0 for d in range(1, 11)})
    cfg = {**CFG, "monthly_budget_usd": 25}
    for i in range(3):
        g.check(cfg, s, NOW + dt.timedelta(minutes=10 * i))
    assert [t for t, _ in world["sent"]] == [
        "AWS is heading over this month's budget"]
    s["days"]["2027-01-10"] = 30.0
    g.check(cfg, s, NOW + dt.timedelta(minutes=40))
    assert world["sent"][-1][0] == "AWS is over this month's budget"
    assert not world["deleted"]


def test_correction_fixes_total_and_month_but_not_pace(world, monkeypatch, tmp_path):
    c = tmp_path / "c.json"
    c.write_text(json.dumps(CFG))
    monkeypatch.setattr(g, "CONFIG", c)
    now = dt.datetime.now(g.UTC)
    s = g.new_state(20, now - dt.timedelta(days=60))
    s["days"] = {now.date().isoformat(): 10.0}
    g.write_state(s)
    g.main(["--set-spent", "25"])
    s = json.loads(g.STATE.read_text())
    assert g.spent(s) == pytest.approx(25)
    assert g.judge_month(CFG, s, now)["spent"] == pytest.approx(5)
    assert s["days"] == {now.date().isoformat(): 10.0}
