import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from issue_filer import classify, plan, issue_body, marker

def run(pkg, reason, cause="", started="2026-12-18T18:00:00Z"):
    return {"name": f"{pkg}-run", "component": pkg, "reason": reason,
            "cause": cause, "started_at": started, "finished_at": started}

def test_classify():
    assert classify("build failed exit 1") == "build"
    assert classify("lock resolve exit 30") == "lock"
    assert classify("OOMKilled") == "oom"
    assert classify("evicted DiskPressure") == "infra"
    assert classify("exit 255 unknown") == "infra"
    assert classify("fetch-source exit 1") == "fetch"
    assert classify("push exit 1") == "push"

def test_plan_only_real_failures():
    snap = {"pipelineruns": [
        run("appstream", "Failed", "lock exit30"),
        run("containerd", "Failed", "build exit1"),
        run("fastfetch", "Failed", "fetch-source exit1"),
        run("cdparanoia", "Failed", "build exit 255"),
        run("bash", "Succeeded"),
        run("gnome-shell", "Running"),
    ]}
    to_file, to_close, skipped = plan(snap)
    assert [f["package"] for f in to_file] == ["appstream", "containerd"]
    assert to_close == ["bash"]
    assert {s["package"] for s in skipped} == {"fastfetch", "cdparanoia"}

def test_latest_wins_and_cap():
    snap = {"pipelineruns": [
        run("git", "Failed", "build exit1", "2026-12-18T10:00:00Z"),
        run("git", "Succeeded", "", "2026-12-18T18:00:00Z"),
    ] + [run(f"p{i}", "Failed", "build exit1") for i in range(15)]}
    to_file, to_close, skipped = plan(snap, cap=10)
    assert len(to_file) == 10 and to_close == ["git"] and len(skipped) == 5

def test_body_marker_and_retrigger():
    f = {"package": "containerd", "class": "build",
         "run": run("containerd", "Failed", "build exit1")}
    b = issue_body(f)
    assert marker("containerd", "build") in b and "/test containerd" in b
