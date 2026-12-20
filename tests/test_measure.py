import importlib.util, pathlib, unittest

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "measure.py"
_s = importlib.util.spec_from_file_location("measure", _p)
m = importlib.util.module_from_spec(_s)
_s.loader.exec_module(m)


def j(s, e, repo="a", wf="ci", day="10"):
    return {"repo": repo, "workflow": wf,
            "started_at": f"2026-12-{day}T10:{s:02d}:00Z",
            "completed_at": f"2026-12-{day}T10:{e:02d}:00Z"}


class RunnerMinutes(unittest.TestCase):
    def test_by_repo_workflow_day(self):
        jobs = [j(0, 10), j(5, 8), j(0, 30, wf="rel"), j(0, 6, day="11"),
                j(0, 4, repo="b")]
        r = m.runner_minutes(jobs)
        self.assertEqual(r["a"]["ci"], {"2026-12-10": 13.0, "2026-12-11": 6.0})
        self.assertEqual(r["a"]["rel"], {"2026-12-10": 30.0})
        self.assertEqual(r["b"]["ci"], {"2026-12-10": 4.0})


class Concurrency(unittest.TestCase):
    def test_peak_mean_per_interval(self):
        # 10-min buckets: [0,10) has job A full + B from 5 -> peak 2, mean 1.5
        jobs = [j(0, 20), j(5, 10)]
        s = m.concurrency_series(jobs, interval_min=10, cap=180)
        self.assertEqual(s[0]["peak"], 2)
        self.assertEqual(s[0]["mean"], 1.5)
        self.assertEqual(s[1]["peak"], 1)
        self.assertEqual(s[1]["mean"], 1.0)
        self.assertEqual(s[0]["start"], "2026-12-10T10:00:00+00:00")

    def test_touching_not_overlapping(self):
        s = m.concurrency_series([j(0, 10), j(10, 20)], 20, 180)
        self.assertEqual(s[0]["peak"], 1)

    def test_cap_flag_and_headroom(self):
        jobs = [j(0, 10), j(0, 10), j(0, 10)]
        s = m.concurrency_series(jobs, 10, cap=2)
        self.assertTrue(s[0]["over_cap"])
        self.assertEqual(s[0]["headroom"], -1)
        s = m.concurrency_series(jobs, 10, cap=3)
        self.assertFalse(s[0]["over_cap"])

    def test_empty(self):
        self.assertEqual(m.concurrency_series([], 10, 180), [])


class Markdown(unittest.TestCase):
    def test_report(self):
        summary = {"window_days": 7, "repos": {"a": {
            "runner_minutes": {"ci": {"2026-12-10": 13.0}},
            "workflow_wait_min": {"ci": {"jobs": 2, "p50": 0.5, "p90": 1.5}}}},
            "concurrency": {"peak": 5, "cap": 180, "intervals_over_cap": 0}}
        md = m.markdown(summary)
        self.assertIn("| a | ci | 2 | 0.5 | 1.5 | 13 |", md)
        self.assertIn("Peak concurrency: **5** of cap 180", md)


class PartialRead(unittest.TestCase):
    def test_failed_read_exit_code_2(self):
        import sys
        from unittest import mock
        argv = ["measure.py", "--repos", "x", "--days", "1"]
        fail = mock.Mock(returncode=1, stderr="403", stdout="")
        m.READ_ERRORS.clear()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(m.subprocess, "run", return_value=fail), \
                mock.patch("builtins.print"):
            self.assertEqual(m.main(), 2)
        m.READ_ERRORS.clear()


if __name__ == "__main__":
    unittest.main()


class Window(unittest.TestCase):
    NOW = m.datetime(2026, 12, 20, 12, tzinfo=m.timezone.utc)

    def test_since_until_inclusive(self):
        self.assertEqual(m.window_days("2026-12-18", "2026-12-19", 7, self.NOW),
                         ["2026-12-18", "2026-12-19"])

    def test_since_only_runs_to_today(self):
        self.assertEqual(m.window_days("2026-12-19", None, 7, self.NOW),
                         ["2026-12-19", "2026-12-20"])

    def test_default_days(self):
        d = m.window_days(None, None, 3, self.NOW)
        self.assertEqual(d, ["2026-12-18", "2026-12-19", "2026-12-20"])

    def test_reversed_raises(self):
        with self.assertRaises(ValueError):
            m.window_days("2026-12-20", "2026-12-19", 7, self.NOW)


class Fanout(unittest.TestCase):
    def test_default_40(self):
        todo, skip = m.fanout_runs(list(range(50)), 40)
        self.assertEqual((len(todo), len(skip)), (40, 10))

    def test_zero_is_no_cap(self):
        todo, skip = m.fanout_runs(list(range(500)), 0)
        self.assertEqual((len(todo), len(skip)), (500, 0))


class Queued(unittest.TestCase):
    def test_queued_series(self):
        def q(c, s, e):
            return {"repo": "a", "workflow": "ci",
                    "created_at": f"2026-12-10T10:{c:02d}:00Z",
                    "started_at": f"2026-12-10T10:{s:02d}:00Z",
                    "completed_at": f"2026-12-10T10:{e:02d}:00Z"}
        # job A waits 2..15 (queued in buckets 0 and 1); job B waits 0..1 (bucket 0)
        series = m.concurrency_series([q(2, 15, 25), q(0, 1, 5)], 10, 180)
        self.assertEqual([x["queued"] for x in series], [2, 1, 0])
        self.assertEqual(series[0]["peak"], 1)

    def test_markdown_peak_queued(self):
        md = m.markdown({"repos": {}, "concurrency": {"peak": 1, "cap": 180,
                                                      "peak_queued": 7}})
        self.assertIn("Peak queued: **7**", md)
