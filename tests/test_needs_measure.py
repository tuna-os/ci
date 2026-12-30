"""escape-hatch#361 before/after figures (scripts/needs-measure.py, ci#231)."""
import importlib.util
import pathlib

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "needs-measure.py"
spec = importlib.util.spec_from_file_location("needs_measure", SCRIPT)
nm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nm)


def job(name, start, end, attempt=1, conclusion="success", failed_step=None):
    return {"name": name, "run_attempt": attempt, "conclusion": conclusion,
            "created_at": f"2026-12-23T10:{start:02}:00Z",
            "started_at": f"2026-12-23T10:{start:02}:00Z",
            "completed_at": f"2026-12-23T10:{end:02}:00Z",
            "steps": [{"name": failed_step, "conclusion": "failure"}] if failed_step else []}


def test_rerun_copies_count_once_and_wall_is_the_first_attempt():
    jobs = [job("e2e / native-shell", 0, 10), job("e2e / e2e", 10, 30),
            # "re-run failed jobs" repeats the job that did not run again
            job("e2e / native-shell", 0, 10, attempt=2),
            job("e2e / e2e", 40, 50, attempt=2)]
    out = nm.summarize([({"id": 1, "conclusion": "success"}, jobs)], days=2)
    assert out["job_min_per_day"] == 20.0  # (10 + 20 + 10) / 2
    assert out["jobs_per_run"] == 2
    assert out["wall_min_p50"] == 30.0
    assert out["peak_jobs"] == 1


def test_failure_rate_ignores_cancelled_runs():
    runs = [({"id": i, "conclusion": c}, []) for i, c in
            enumerate(["success", "failure", "cancelled", "skipped"])]
    out = nm.summarize(runs, days=7)
    assert (out["runs"], out["failed"], out["decided"]) == (4, 1, 2)


def test_handoff_candidates_name_the_step_and_a_failed_producer():
    run = {"id": 1, "html_url": "u"}
    bad = job("e2e / e2e", 0, 1, conclusion="failure", failed_step="Download the native engine")
    other = job("e2e / e2e", 0, 1, conclusion="failure", failed_step="Run the E2E")
    assert nm.handoff_failures(run, [other]) == []
    assert nm.handoff_failures(run, [bad]) == [
        {"url": "u", "job": "e2e / e2e", "step": "Download the native engine",
         "producer_failed": False}]
    producer = job("e2e / native-engine", 0, 1, conclusion="failure")
    assert nm.handoff_failures(run, [producer, bad])[0]["producer_failed"] is True


def test_installer_staging_step_is_a_handoff_step():
    # It reads status.txt and the installers from the native-installer artifact.
    step = "Stage the native setup and preview installers"
    bad = job("e2e / e2e", 0, 1, conclusion="failure", failed_step=step)
    assert [h["step"] for h in nm.handoff_failures({"id": 1}, [bad])] == [step]
