"""PaC check-run measurement (issue #67 follow-up): offline fixtures only."""
import contextlib
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "pac-checks-measure.py"
_s = importlib.util.spec_from_file_location("pac_checks_measure", _p)
pm = importlib.util.module_from_spec(_s)
_s.loader.exec_module(pm)

PAC_APP = {"name": "Pipelines as Code", "slug": "pipelines-as-code"}
START = datetime(2026, 12, 21, tzinfo=timezone.utc)
END = datetime(2026, 12, 22, tzinfo=timezone.utc)


def check(name="Pipelines as Code CI / tunaos-build", conclusion="success",
          started="2026-12-21T10:00:00Z", completed="2026-12-21T10:10:00Z",
          app=PAC_APP, title=None, summary=None):
    return {
        "name": name,
        "status": "completed" if completed else "in_progress",
        "conclusion": conclusion,
        "started_at": started,
        "completed_at": completed,
        "app": app,
        "output": {"title": title, "summary": summary},
    }


class Filter(unittest.TestCase):
    def test_prefix_or_pac_app(self):
        self.assertTrue(pm.is_pac_check(check()))
        self.assertTrue(pm.is_pac_check(check(name="Pipelines as Code CI / x", app={})))
        self.assertTrue(pm.is_pac_check(check(name="other", app={"name": "Pipelines as Code"})))
        self.assertTrue(pm.is_pac_check(check(name="other", app={"slug": "pipelines-as-code"})))
        self.assertFalse(pm.is_pac_check(check(name="ci / build", app={"name": "GitHub Actions"})))
        self.assertFalse(pm.is_pac_check(check(name="", app=None)))


class Timeout(unittest.TestCase):
    def test_conclusion_and_text(self):
        self.assertTrue(pm.is_timeout(check(conclusion="timed_out")))
        self.assertTrue(pm.is_timeout(check(conclusion="failure", title="PipelineRunTimeout")))
        self.assertTrue(pm.is_timeout(check(conclusion="failure", summary="step timed out")))
        self.assertTrue(pm.is_timeout(check(conclusion="failure", summary="Timeout waiting")))
        self.assertFalse(pm.is_timeout(check(conclusion="failure", title="build failed",
                                             summary="exit code 1")))
        self.assertFalse(pm.is_timeout(check(conclusion="success")))


class Windows(unittest.TestCase):
    def test_inclusive_dates_and_split(self):
        self.assertEqual(
            [(label, s.isoformat(), e.isoformat())
             for label, s, e in pm.make_windows("2026-12-18", "2026-12-20")],
            [("all", "2026-12-18T00:00:00+00:00", "2026-12-21T00:00:00+00:00")])
        self.assertEqual(
            [(label, s.isoformat(), e.isoformat()) for label, s, e in
             pm.make_windows("2026-12-18", "2026-12-27", "2026-12-21T00:00:00Z")],
            [("before", "2026-12-18T00:00:00+00:00", "2026-12-21T00:00:00+00:00"),
             ("after", "2026-12-21T00:00:00+00:00", "2026-12-28T00:00:00+00:00")])

    def test_rejects_bad_split_and_reversed_dates(self):
        with self.assertRaises(ValueError):
            pm.make_windows("2026-12-28", "2026-12-27")
        with self.assertRaises(ValueError):
            pm.make_windows("2026-12-18", "2026-12-27", "2026-12-17T00:00:00Z")

    def test_finished_window_uses_completed_at(self):
        checks = [
            check(completed="2026-12-21T23:59:59Z"),
            check(name="Pipelines as Code CI / next", completed="2026-12-22T00:00:00Z"),
        ]
        self.assertEqual(pm.summarize_checks(checks, START, END)["finished"], 1)


class Summary(unittest.TestCase):
    def test_percentiles_median_p90(self):
        self.assertEqual(pm.percentile([10, 20, 30, 40], 50), 25.0)
        self.assertEqual(pm.percentile([10, 20, 30, 40], 90), 37.0)
        self.assertIsNone(pm.percentile([], 50))

    def test_finished_shares_and_durations(self):
        checks = [
            check(conclusion="success", started="2026-12-21T10:00:00Z",
                  completed="2026-12-21T10:10:00Z"),
            check(name="Pipelines as Code CI / b", conclusion="timed_out",
                  started="2026-12-21T10:00:00Z", completed="2026-12-21T10:20:00Z"),
            check(name="Pipelines as Code CI / c", conclusion="cancelled",
                  started="2026-12-21T10:00:00Z", completed="2026-12-21T10:30:00Z"),
            check(name="Pipelines as Code CI / d", conclusion="failure",
                  started="2026-12-21T10:00:00Z", completed="2026-12-21T10:40:00Z",
                  summary="PipelineRunTimeout"),
            check(name="Pipelines as Code CI / e", conclusion=None, completed=None),
        ]
        s = pm.summarize_checks(checks, START, END)
        self.assertEqual(s["finished"], 4)
        self.assertEqual(s["succeeded"], 1)
        self.assertEqual(s["succeeded_share"], 0.25)
        self.assertEqual(s["timeouts"], 2)
        self.assertEqual(s["timeout_share"], 0.5)
        self.assertEqual(s["cancelled"], 1)
        self.assertEqual(s["median_duration_min"], 25.0)
        self.assertEqual(s["p90_duration_min"], 37.0)


class Concurrency(unittest.TestCase):
    def test_sweep_peak_and_time_weighted_mean(self):
        intervals = [
            ("2026-12-21T10:00:00Z", "2026-12-21T10:10:00Z"),
            ("2026-12-21T10:00:00Z", "2026-12-21T10:10:00Z"),
            ("2026-12-21T10:05:00Z", "2026-12-21T10:15:00Z"),
        ]
        self.assertEqual(pm.concurrency_sweep(intervals), {"peak": 3, "mean": 2.0})

    def test_touching_empty_and_clipped(self):
        self.assertEqual(pm.concurrency_sweep([
            ("2026-12-21T10:00:00Z", "2026-12-21T10:10:00Z"),
            ("2026-12-21T10:10:00Z", "2026-12-21T10:20:00Z"),
        ]), {"peak": 1, "mean": 1.0})
        self.assertEqual(pm.concurrency_sweep([]), {"peak": 0, "mean": 0.0})
        self.assertEqual(pm.concurrency_sweep(
            [("2026-12-21T09:00:00Z", "2026-12-21T11:00:00Z")], START, END),
            {"peak": 1, "mean": round(2 / 24, 3)})


class CommitsAndPRs(unittest.TestCase):
    def test_pr_heads_deduped_and_windowed(self):
        pulls = [
            {"updated_at": "2026-12-21T10:00:00Z", "head": {"sha": "b"}},
            {"updated_at": "2026-12-21T11:00:00Z", "head": {"sha": "a"}},
            {"updated_at": "2026-12-21T12:00:00Z", "head": {"sha": "b"}},
            {"updated_at": "2026-12-20T12:00:00Z", "head": {"sha": "old"}},
        ]
        self.assertEqual(pm.pr_head_shas(pulls, START, END), ["b", "a"])

    def test_commits_use_committer_date(self):
        commits = [
            {"sha": "a", "commit": {"committer": {"date": "2026-12-21T01:00:00Z"}}},
            {"sha": "b", "commit": {"committer": {"date": "2026-12-22T01:00:00Z"}}},
        ]
        self.assertEqual(pm.commits_in_window(commits, START, END), ["a"])


class PartialResults(unittest.TestCase):
    def test_unreadable_repo_exits_2_and_writes_partial_json(self):
        class FailingApi:
            def __init__(self, **kwargs):
                self.calls = 0

            def get(self, path):
                raise pm.ReadError("no access")

        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "pac.json"
            with mock.patch.object(pm, "Api", lambda **kwargs: FailingApi()), \
                    contextlib.redirect_stdout(io.StringIO()):
                rc = pm.main(["--repos", "private", "--since", "2026-12-21",
                              "--until", "2026-12-21", "--out", str(out)])
            report = json.loads(out.read_text())
        self.assertEqual(rc, 2)
        self.assertTrue(report["partial"])
        self.assertEqual(report["partial_reason"], "repo read errors")
        self.assertIn("no access", report["repos"]["private"]["error"])


if __name__ == "__main__":
    unittest.main()
