import importlib.util, pathlib, unittest

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "measure.py"
_s = importlib.util.spec_from_file_location("measure", _p)
m = importlib.util.module_from_spec(_s)
_s.loader.exec_module(m)


def j(s, e, repo="a", wf="ci", day="10"):
    return {"repo": repo, "workflow": wf,
            "started_at": f"2026-12-{day}T10:{s:02d}:00Z",
            "completed_at": f"2026-12-{day}T10:{e:02d}:00Z"}


class FakeGh:
    def __init__(self, per_query):
        self.per_query, self.calls = per_query, []

    def __call__(self, path):
        self.calls.append(path)
        return [{"workflow_runs": self.per_query(path)}]


def _runs(ids):
    return [{"id": i} for i in ids]


class ListDayRuns(unittest.TestCase):
    def test_under_cap_one_query(self):
        g = FakeGh(lambda p: _runs(range(5)))
        runs, trunc = m.list_day_runs(g, "o", "r", "2026-12-19")
        self.assertEqual(len(g.calls), 1)
        self.assertEqual((len(runs), trunc), (5, []))

    def test_at_cap_splits_hourly_and_dedupes(self):
        def q(p):
            if "T" not in p.split("created=")[1]:
                return _runs(range(1000))
            return _runs([1, 2])  # same ids every hour
        g = FakeGh(q)
        runs, trunc = m.list_day_runs(g, "o", "r", "2026-12-19")
        self.assertEqual(len(g.calls), 25)
        self.assertIn("created=2026-12-19T00:00:00Z..2026-12-19T00:59:59Z", g.calls[1])
        self.assertEqual(sorted(r["id"] for r in runs), [1, 2])
        self.assertEqual(trunc, [])

    def test_capped_hour_reported(self):
        def q(p):
            c = p.split("created=")[1]
            if "T05:" in c:
                return _runs(range(1000))
            if "T" not in c:
                return _runs(range(1000))
            return []
        runs, trunc = m.list_day_runs(FakeGh(q), "o", "r", "2026-12-19")
        self.assertEqual(trunc, ["2026-12-19T05"])
        self.assertEqual(len(runs), 1000)

    def test_markdown_shows_truncated(self):
        md = m.markdown({"repos": {"r": {"truncated_days": ["2026-12-19T05"]}}})
        self.assertIn("2026-12-19T05", md)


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


REPO_SUMMARY = {"generated_at": "2026-12-21T00:00:00+00:00", "window_days": 7,
                "repos": {"a": {
                    "runs_sampled": 3, "jobs": 2, "phantom_excluded": 1,
                    "queue_wait_min": {"p50": 0.5, "p90": 1.5, "max": 2.0},
                    "exec_min": {"p50": 4.0, "p90": 9.0, "total": 13},
                    "runner_minutes": {"ci": {"2026-12-10": 13.0}},
                    "workflow_wait_min": {}}},
                "concurrency": {"peak": 5, "cap": 180, "intervals_over_cap": 0,
                                "peak_queued": 7, "series": [{"peak": 5}]},
                "concurrency_by_event": {"pull_request": {
                    "peak": 3, "peak_queued": 2}}}


class RepoTable(unittest.TestCase):
    def test_per_repo_table_first(self):
        md = m.markdown(REPO_SUMMARY)
        hdr = ("| repo | runs sampled | jobs | phantom excluded | wait p50/p90/max (min) "
               "| exec p50/p90 (min) | exec total (runner-min) |")
        self.assertIn(hdr, md)
        self.assertIn("| a | 3 | 2 | 1 | 0.5 / 1.5 / 2.0 | 4.0 / 9.0 | 13 |", md)
        self.assertLess(md.index(hdr), md.index("| repo | workflow |"))


class Jsonl(unittest.TestCase):
    def test_append_twice_two_lines(self):
        import json, tempfile, os
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "h.jsonl")
            m.append_jsonl(path, REPO_SUMMARY)
            m.append_jsonl(path, REPO_SUMMARY)
            lines = open(path).read().splitlines()
            self.assertEqual(len(lines), 2)
            rec = json.loads(lines[0])
            self.assertEqual(rec["window_days"], 7)
            self.assertNotIn("runner_minutes", rec["repos"]["a"])
            self.assertNotIn("series", rec["concurrency"])
            self.assertEqual(rec["concurrency"],
                             {"peak": 5, "cap": 180, "intervals_over_cap": 0,
                              "peak_queued": 7})
            self.assertEqual(rec["concurrency_by_event"],
                             {"pull_request": {"peak": 3, "peak_queued": 2}})
            self.assertFalse(rec["partial"])
            self.assertEqual(rec["read_errors"], 0)

    def test_partial_recorded(self):
        import json, tempfile, os
        s = dict(REPO_SUMMARY, partial=True, read_errors=["repos/x/a", "repos/x/b"])
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "h.jsonl")
            m.append_jsonl(path, s)
            rec = json.loads(open(path).read())
            self.assertTrue(rec["partial"])
            self.assertEqual(rec["read_errors"], 2)


class PartialRead(unittest.TestCase):
    def test_failed_read_exit_code_2(self):
        import sys
        from unittest import mock
        import json, tempfile, os
        d = tempfile.mkdtemp()
        out, jl = os.path.join(d, "o.json"), os.path.join(d, "l.jsonl")
        argv = ["measure.py", "--repos", "x", "--days", "1", "--out", out, "--jsonl", jl]
        fail = mock.Mock(returncode=1, stderr="403", stdout="")
        m.READ_ERRORS.clear()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(m.subprocess, "run", return_value=fail), \
                mock.patch("builtins.print"):
            self.assertEqual(m.main(), 2)
        self.assertTrue(json.load(open(out))["partial"])
        self.assertGreater(len(json.load(open(out))["read_errors"]), 0)
        self.assertTrue(json.loads(open(jl).read())["partial"])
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


class Budget(unittest.TestCase):
    def test_spent_not_spent_unlimited(self):
        self.assertTrue(m.budget_spent(0, 1, now=61))
        self.assertFalse(m.budget_spent(0, 1, now=59))
        self.assertFalse(m.budget_spent(0, 0, now=10**9))

    def test_exhausted_budget_partial_exit_2_outputs_written(self):
        import sys, json, tempfile, os
        from unittest import mock
        d = tempfile.mkdtemp()
        out, md, jl = (os.path.join(d, n) for n in ("o.json", "r.md", "l.jsonl"))
        argv = ["measure.py", "--repos", "x", "--days", "1", "--budget-minutes", "0.0001",
                "--out", out, "--markdown", md, "--jsonl", jl]
        runs = json.dumps({"workflow_runs": [{"id": 1, "name": "w"}, {"id": 2, "name": "w"}]})
        ok = mock.Mock(returncode=0, stderr="", stdout=runs)
        m.READ_ERRORS.clear()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(m.subprocess, "run", return_value=ok) as run, \
                mock.patch.object(m, "budget_spent", return_value=True), \
                mock.patch("builtins.print"):
            self.assertEqual(m.main(), 2)
        self.assertEqual(run.call_count, 1)  # run listing only, no jobs fetch
        r = json.load(open(out))
        self.assertTrue(r["partial"])
        self.assertEqual(r["partial_reason"], "time budget")
        self.assertEqual(r["repos"]["x"]["runs_skipped"], 2)
        self.assertTrue(os.path.getsize(md) and os.path.getsize(jl))
        m.READ_ERRORS.clear()


class EventMeasurements(unittest.TestCase):
    def test_headline_reports_partial_pull_request_measurements(self):
        import json, os, sys, tempfile
        from unittest import mock

        runs = [{"id": 1, "name": "ci", "event": "pull_request"},
                {"id": 2, "name": "ci", "event": "push"}]
        jobs = {
            1: [{"created_at": "2026-12-10T10:00:00Z",
                 "started_at": "2026-12-10T10:02:00Z",
                 "completed_at": "2026-12-10T10:20:00Z"},
                {"created_at": "2026-12-10T10:00:00Z",
                 "started_at": "2026-12-10T10:03:00Z",
                 "completed_at": "2026-12-10T10:21:00Z"}],
            2: [{"created_at": "2026-12-10T10:00:00Z",
                 "started_at": "2026-12-10T10:04:00Z",
                 "completed_at": "2026-12-10T10:22:00Z"}],
        }

        def response(args, **kwargs):
            path = args[-1]
            if path == "repos/tuna-os/b/actions/runs?status=completed&created=2026-12-10&per_page=100":
                return mock.Mock(returncode=1, stderr="403", stdout="")
            if "/actions/runs/" in path:
                run_id = int(path.split("/actions/runs/")[1].split("/")[0])
                body = {"jobs": jobs[run_id]}
            else:
                body = {"workflow_runs": runs}
            return mock.Mock(returncode=0, stderr="", stdout=json.dumps(body))

        with tempfile.TemporaryDirectory() as d:
            out, md = os.path.join(d, "summary.json"), os.path.join(d, "report.md")
            argv = ["measure.py", "--repos", "a,b", "--since", "2026-12-10",
                    "--until", "2026-12-10", "--max-runs-per-day", "0",
                    "--budget-minutes", "0", "--out", out, "--markdown", md]
            m.READ_ERRORS.clear()
            with mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(m.subprocess, "run", side_effect=response), \
                    mock.patch("builtins.print"):
                self.assertEqual(m.main(), 2)
            serialized = open(out).read()
            summary = json.loads(serialized)
            report = open(md).read()
            m.READ_ERRORS.clear()

        headline = summary["headline"]
        self.assertLess(serialized.index('"headline"'), serialized.index('"repos"'))
        self.assertTrue(headline["partial"])
        self.assertEqual(headline["read_errors_count"], 1)
        self.assertEqual(headline["read_errors"], [
            "repos/tuna-os/b/actions/runs?status=completed&created=2026-12-10&per_page=100"])
        self.assertEqual(headline["concurrency"], {
            "peak": 3, "peak_queued": 3})
        self.assertEqual(headline["concurrency_by_event"]["pull_request"], {
            "peak": 2, "peak_queued": 2})
        self.assertEqual(headline["repos"]["a"]["pull_request"], {
            "jobs": 2, "p50": 2.0, "p90": 3.0})
        self.assertIn("Partial: **yes**", report.splitlines()[0])

    def test_mixed_trigger_waits_and_pull_request_concurrency(self):
        import json, os, sys, tempfile
        from unittest import mock

        runs = [{"id": 1, "name": "ci", "event": "pull_request"},
                {"id": 2, "name": "ci", "event": "push"},
                {"id": 3, "name": "ci"}]
        jobs = {
            1: [{"created_at": "2026-12-10T10:00:00Z",
                 "started_at": "2026-12-10T10:02:00Z",
                 "completed_at": "2026-12-10T10:20:00Z"},
                {"created_at": "2026-12-10T10:00:00Z",
                 "started_at": "2026-12-10T10:03:00Z",
                 "completed_at": "2026-12-10T10:21:00Z"}],
            2: [{"created_at": "2026-12-10T10:00:00Z",
                 "started_at": "2026-12-10T10:04:00Z",
                 "completed_at": "2026-12-10T10:22:00Z"}],
            3: [{"created_at": "2026-12-10T10:00:00Z",
                 "started_at": "2026-12-10T10:05:00Z",
                 "completed_at": "2026-12-10T10:23:00Z"}],
        }

        def response(args, **kwargs):
            path = args[-1]
            if "/actions/runs/" in path:
                run_id = int(path.split("/actions/runs/")[1].split("/")[0])
                body = {"jobs": jobs[run_id]}
            else:
                body = {"workflow_runs": runs}
            return mock.Mock(returncode=0, stderr="", stdout=json.dumps(body))

        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "summary.json")
            argv = ["measure.py", "--repos", "a", "--since", "2026-12-10",
                    "--until", "2026-12-10", "--max-runs-per-day", "0",
                    "--budget-minutes", "0", "--out", out]
            m.READ_ERRORS.clear()
            with mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(m.subprocess, "run", side_effect=response), \
                    mock.patch("builtins.print"):
                self.assertEqual(m.main(), 0)
            summary = json.load(open(out))

        self.assertEqual(summary["repos"]["a"]["event_wait_min"], {
            "pull_request": {"jobs": 2, "p50": 2.0, "p90": 3.0},
            "push": {"jobs": 1, "p50": 4.0, "p90": 4.0},
            "?": {"jobs": 1, "p50": 5.0, "p90": 5.0},
        })
        self.assertEqual(summary["concurrency_by_event"]["pull_request"], {
            "peak": 2, "peak_queued": 2,
        })
        m.READ_ERRORS.clear()

    def test_markdown_reports_event_waits_and_pull_request_concurrency(self):
        summary = {
            "repos": {"a": {"event_wait_min": {
                "pull_request": {"jobs": 2, "p50": 2.0, "p90": 3.0},
                "push": {"jobs": 1, "p50": 4.0, "p90": 4.0},
            }}},
            "concurrency_by_event": {"pull_request": {"peak": 2, "peak_queued": 2}},
        }
        md = m.markdown(summary)
        self.assertIn("| a | pull_request | 2 | 2.0 | 3.0 |", md)
        self.assertIn("| a | push | 1 | 4.0 | 4.0 |", md)
        self.assertIn("pull_request-only concurrency peak: **2**; peak_queued: **2**", md)


V2 = ".github/workflows/v2-tests.yml"


def _job(s, e, conclusion="success", day="10"):
    return {"created_at": f"2026-12-{day}T10:00:00Z",
            "started_at": f"2026-12-{day}T10:{s:02d}:00Z",
            "completed_at": f"2026-12-{day}T10:{e:02d}:00Z",
            "conclusion": conclusion}


def _run_main(argv_extra, runs, jobs):
    import json, os, sys, tempfile
    from unittest import mock

    def response(args, **kwargs):
        path = args[-1]
        if "/actions/runs/" in path:
            rid = int(path.split("/actions/runs/")[1].split("/")[0])
            body = {"jobs": jobs[rid]}
        else:
            body = {"workflow_runs": runs}
        return mock.Mock(returncode=0, stderr="", stdout=json.dumps(body))

    with tempfile.TemporaryDirectory() as d:
        out, md = os.path.join(d, "s.json"), os.path.join(d, "r.md")
        argv = ["measure.py", "--repos", "a", "--since", "2026-12-10",
                "--until", "2026-12-10", "--max-runs-per-day", "0",
                "--budget-minutes", "0", "--out", out, "--markdown", md] + argv_extra
        m.READ_ERRORS.clear()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(m.subprocess, "run", side_effect=response), \
                mock.patch("builtins.print"):
            rc = m.main()
        res = json.load(open(out)), open(md).read(), rc
    m.READ_ERRORS.clear()
    return res


def _hive_runs():
    mk = lambda i, path, event, concl: {
        "id": i, "name": "v2", "path": path, "event": event,
        "conclusion": concl, "created_at": "2026-12-10T10:00:00Z"}
    return [mk(1, V2, "schedule", "success"),
            mk(2, V2, "schedule", "failure"),
            mk(3, V2, "push", "success"),
            mk(4, ".github/workflows/other.yml", "schedule", "success")]


def _hive_jobs():
    return {1: [_job(1, 11), _job(2, 6)],               # 14 runner-min, wall 10
            2: [_job(0, 4), _job(2, 8), _job(20, 30)],  # 20 runner-min, wall 30
            3: [_job(0, 5)], 4: [_job(0, 5)]}


class FilteredRuns(unittest.TestCase):
    RUNS = [{"id": 1, "path": V2, "event": "schedule"},
            {"id": 2, "path": V2, "event": "push"},
            {"id": 3, "path": "other.yml", "event": "schedule"}]

    def test_wrong_path_or_event_excluded(self):
        ids = lambda **kw: [r["id"] for r in m.filter_runs(self.RUNS, **kw)]
        self.assertEqual(ids(workflow_path=V2), [1, 2])
        self.assertEqual(ids(event="schedule"), [1, 3])
        self.assertEqual(ids(workflow_path=V2, event="schedule"), [1])

    def test_no_filter_keeps_all(self):
        self.assertEqual(m.filter_runs(self.RUNS), self.RUNS)

    def test_run_record_stats(self):
        rec, ran = m.run_record(
            {"id": 7, "created_at": "2026-12-10T10:00:00Z", "conclusion": "failure"},
            [_job(1, 11), _job(2, 6), _job(3, 3, "skipped"),
             {"created_at": "2026-12-10T10:00:00Z", "started_at": None,
              "completed_at": None}])
        self.assertEqual((rec["id"], rec["jobs"], rec["runner_min"], rec["wall_min"],
                          rec["conclusion"]), (7, 2, 14.0, 10.0, "failure"))
        self.assertEqual(len(ran), 2)

    def test_main_filters_and_reports_block(self):
        s, md, rc = _run_main(["--workflow-path", V2, "--event", "schedule"],
                              _hive_runs(), _hive_jobs())
        self.assertEqual(rc, 0)
        self.assertEqual(s["repos"]["a"]["runs_sampled"], 2)
        b = s["repos"]["a"]["runs_filtered"]
        self.assertEqual((b["runs"], b["runs_per_day"]), (2, 2.0))
        self.assertEqual(b["jobs_per_run"], {"p50": 2, "p90": 3})
        self.assertEqual(b["runner_min_per_day"], 34.0)  # (14 + 20) / 1 day
        self.assertEqual(b["wall_min"], {"p50": 10.0, "max": 30.0})
        self.assertEqual(b["peak_concurrent_jobs"], 4)  # 10:02-10:04 overlap
        self.assertEqual(b["runs_by_day"], {"2026-12-10": 2})
        self.assertIn("### Filtered runs", md)
        self.assertIn(f"workflow path: {V2}", md)

    def test_failure_rate(self):
        rs = [{"conclusion": c, "wall_min": 1.0, "jobs": 1, "runner_min": 1.0,
               "created_at": "2026-12-10T10:00:00Z"}
              for c in ("success", "failure", "failure", "success")]
        b = m.filtered_block(rs, rs, [], 2)
        self.assertEqual((b["failure_rate"], b["failed_runs"], b["completed_runs"]),
                         (0.5, 2, 4))
        self.assertEqual(b["runs_per_day"], 2.0)
        self.assertIsNone(m.filtered_block([], [], [], 1)["failure_rate"])

    def test_cap_keeps_listed_count_and_shows_shortfall(self):
        s, md, rc = _run_main(["--workflow-path", V2, "--event", "schedule",
                               "--max-runs-per-day", "1"], _hive_runs(), _hive_jobs())
        self.assertEqual(rc, 0)
        b = s["repos"]["a"]["runs_filtered"]
        self.assertEqual((b["runs"], b["runs_sampled"], b["runs_per_day"]), (2, 1, 2.0))
        self.assertEqual(b["runs_by_day"], {"2026-12-10": 2})
        self.assertFalse(b["complete"])
        self.assertEqual(len(b["records"]), 1)
        self.assertEqual((b["completed_runs"], b["failed_runs"]), (2, 1))
        self.assertEqual(b["failure_rate"], 0.5)  # from listed runs, not the sample
        self.assertIn("only 1 of 2 listed runs", md)

    def test_no_cap_is_complete(self):
        s, md, _ = _run_main(["--workflow-path", V2, "--event", "schedule",
                              "--max-runs-per-day", "0"], _hive_runs(), _hive_jobs())
        b = s["repos"]["a"]["runs_filtered"]
        self.assertTrue(b["complete"])
        self.assertNotIn("listed runs were fanned out", md)

    def test_default_output_unchanged(self):
        s, md, rc = _run_main([], _hive_runs(), _hive_jobs())
        self.assertEqual(rc, 0)
        self.assertEqual(s["repos"]["a"]["runs_sampled"], 4)
        self.assertNotIn("runs_filtered", s["repos"]["a"])
        self.assertNotIn("filters", s)
        self.assertNotIn("filtered", s["note"])
        self.assertNotIn("Filtered runs", md)
        self.assertEqual(s["repos"]["a"]["jobs"], 7)


def _jf(s, labels=None, group=None, conclusion="success"):
    job = _job(s, s + 5, conclusion)
    if labels is not None:
        job["labels"] = labels
    if group is not None:
        job["runner_group_name"] = group
    return job


def _fields_runs():
    base = {"name": "ci", "event": "pull_request",
            "repository": {"full_name": "o/a"}}
    return [dict(base, id=1, head_repository={"full_name": "x/a"}),
            dict(base, id=2, head_repository={"full_name": "o/a"}),
            dict(base, id=3)]


def _fields_jobs():
    return {1: [_jf(2, ["self-hosted", "linux"], "karnataka"),
                _jf(4, ["linux", "self-hosted"], "karnataka")],
            2: [_jf(6, [], None, "failure")],
            3: [_jf(8, ["ubuntu-latest"], "GitHub Actions")]}


class JobFields(unittest.TestCase):
    def setUp(self):
        s, self.md, rc = _run_main([], _fields_runs(), _fields_jobs())
        self.assertEqual(rc, 0)
        self.r = s["repos"]["a"]

    def test_label_grouping_sorted_and_no_label(self):
        self.assertEqual(self.r["label_wait_min"], {
            "(none)": {"jobs": 1, "p50": 6.0, "p90": 6.0},
            "linux,self-hosted": {"jobs": 2, "p50": 2.0, "p90": 4.0},
            "ubuntu-latest": {"jobs": 1, "p50": 8.0, "p90": 8.0}})

    def test_fork_internal_unknown(self):
        self.assertEqual(self.r["fork_wait_min"], {
            "fork": {"jobs": 2, "p50": 2.0, "p90": 4.0},
            "internal": {"jobs": 1, "p50": 6.0, "p90": 6.0},
            "unknown": {"jobs": 1, "p50": 8.0, "p90": 8.0}})

    def test_runner_group_grouping(self):
        self.assertEqual(self.r["runner_group_wait_min"], {
            "(none)": {"jobs": 1, "p50": 6.0, "p90": 6.0},
            "GitHub Actions": {"jobs": 1, "p50": 8.0, "p90": 8.0},
            "karnataka": {"jobs": 2, "p50": 2.0, "p90": 4.0}})

    def test_conclusion_counts(self):
        self.assertEqual(self.r["conclusion_counts"],
                         {"failure": 1, "success": 3})

    def test_markdown_label_table(self):
        self.assertIn("| repo | labels | jobs | wait p50 (min) | wait p90 (min) |",
                      self.md)
        self.assertIn("| a | linux,self-hosted | 2 | 2.0 | 4.0 |", self.md)

    def test_jsonl_keeps_new_dicts_out(self):
        import json, os, tempfile
        s = {"repos": {"a": dict(self.r, jobs=4)}}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "h.jsonl")
            m.append_jsonl(path, s)
            line = json.loads(open(path).read())
        for k in ("label_wait_min", "fork_wait_min", "runner_group_wait_min",
                  "conclusion_counts"):
            self.assertNotIn(k, line["repos"]["a"])
        self.assertEqual(line["repos"]["a"]["jobs"], 4)

    def test_old_fixture_keeps_existing_keys(self):
        s, _, rc = _run_main([], _hive_runs(), _hive_jobs())
        r = s["repos"]["a"]
        for k in ("runs_sampled", "runs_fanned_out", "runs_skipped",
                  "truncated_days", "jobs", "phantom_excluded", "queue_wait_min",
                  "exec_min", "runner_minutes", "workflow_wait_min",
                  "event_wait_min"):
            self.assertIn(k, r)
        self.assertEqual(r["jobs"], 7)
        self.assertEqual(r["label_wait_min"]["(none)"]["jobs"], 7)
        self.assertEqual(r["fork_wait_min"], {"unknown": r["fork_wait_min"]["unknown"]})
        self.assertEqual(r["runner_group_wait_min"].keys(), {"(none)"})
