import contextlib, importlib.util, io, json, pathlib, tempfile, unittest

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "rerun-audit.py"
_s = importlib.util.spec_from_file_location("rerun_audit", _p)
ra = importlib.util.module_from_spec(_s)
_s.loader.exec_module(ra)


def job(name, concl, mins=10):
    return {"name": name, "conclusion": concl,
            "started_at": "2026-12-10T10:00:00Z",
            "completed_at": f"2026-12-10T10:{mins:02d}:00Z"}


def run(id, created, concl="failure", event="push", attempt=1, sha="a1",
        updated=None):
    return {"id": id, "name": "ci", "workflow_id": 1, "head_sha": sha,
            "event": event, "run_attempt": attempt, "conclusion": concl,
            "created_at": created, "run_started_at": created,
            "updated_at": updated or created}


class Classify(unittest.TestCase):
    def test_deterministic_red(self):
        r = ra.classify_rerun([job("t", "failure")], [job("t", "failure", 5)])
        self.assertEqual(r, {"t": ("deterministic-red", 5.0)})

    def test_flake_recovered(self):
        r = ra.classify_rerun([job("t", "failure"), job("ok", "success")],
                              [job("t", "success", 7)])
        self.assertEqual(r, {"t": ("flake-recovered", 7.0)})


class Retries(unittest.TestCase):
    F = run(1, "2026-12-10T10:00:00Z", updated="2026-12-10T10:30:00Z")

    def test_inside_window(self):
        r = run(2, "2026-12-10T14:00:00Z", event="workflow_dispatch", concl="success")
        self.assertEqual(len(ra.find_dispatch_retries([self.F, r])), 1)

    def test_outside_window(self):
        r = run(2, "2026-12-10T17:00:00Z", event="workflow_dispatch")
        self.assertEqual(ra.find_dispatch_retries([self.F, r]), [])

    def test_different_sha(self):
        r = run(2, "2026-12-10T11:00:00Z", sha="b2")
        self.assertEqual(ra.find_dispatch_retries([self.F, r]), [])

    def test_several_failed_same_bucket(self):
        old = run(5, "2026-12-09T01:00:00Z", updated="2026-12-09T01:30:00Z", event="schedule")
        early = run(6, "2026-12-10T08:00:00Z", updated="2026-12-10T09:00:00Z", event="schedule")
        late = run(7, "2026-12-10T12:00:00Z", updated="2026-12-10T13:00:00Z", event="schedule")
        r = run(2, "2026-12-10T14:00:00Z", event="workflow_dispatch")
        got = ra.find_dispatch_retries([old, early, late, r])
        self.assertEqual([(a["id"], b["id"]) for a, b in got], [(2, 6)])


class Audit(unittest.TestCase):
    def setUp(self):
        self.runs = [run(10, "2026-12-10T10:00:00Z", attempt=2),
                     run(11, "2026-12-10T10:00:00Z", attempt=2, sha="c"),
                     run(12, "2026-12-11T10:00:00Z", attempt=2, sha="d"),
                     run(1, "2026-12-12T10:00:00Z"),
                     run(2, "2026-12-12T11:00:00Z", event="workflow_dispatch",
                         concl="success", sha="a1")]
        self.runs[3]["head_sha"] = "a1"
        jobs = {(10, 1): [job("t", "failure")], (10, 2): [job("t", "failure", 4)],
                (11, 1): [job("t", "failure")], (11, 2): [job("t", "success", 6)],
                (12, 1): [job("t", "failure")], (12, 2): [job("t", "success", 8)],
                (2, 1): [job("b", "success", 3)]}
        self.get = lambda r, n: jobs.get((r["id"], n), [])

    def test_stats(self):
        s = ra.audit_repo(self.runs, self.get)["ci"]
        self.assertEqual((s["reruns"], s["deterministic-red"], s["flake-recovered"]),
                         (3, 1, 2))
        self.assertEqual((s["det_min"], s["flake_min"]), (4.0, 14.0))
        self.assertEqual((s["retries"], s["retry_failed"], s["retry_min"]), (1, 0, 3.0))
        self.assertEqual(ra.flake_candidates({"ci": s}), [(("ci", "t"), 2)])

    def test_check_exit_code(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "x"
            p.mkdir()
            (p / "runs.json").write_text(json.dumps(self.runs[:1]))
            (p / "jobs-10-1.json").write_text(json.dumps([job("t", "failure")]))
            (p / "jobs-10-2.json").write_text(json.dumps([job("t", "failure")]))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(ra.main(["--repos", "x", "--json-dir", d]), 0)
                self.assertEqual(ra.main(["--repos", "x", "--json-dir", d, "--check"]), 1)
                self.assertEqual(ra.main(["--repos", "x", "--json-dir", d, "--check", "--max", "1"]), 0)

    def test_fetch_failure_fails_run(self):
        def bad_runs(repo, days):
            raise ra.FetchError("boom")

        for src in (bad_runs,):
            for extra in ([], ["--check"]):
                with contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()) as err:
                    rc = ra.main(["--repos", "x"] + extra, source=src)
                self.assertEqual(rc, 2)
                self.assertIn("ERROR: x", err.getvalue())

    def test_job_fetch_failure_skips_run(self):
        def src(repo, days):
            def get(r, attempt):
                if r["id"] == 10:
                    raise ra.FetchError("502")
                return [job("t", "failure" if attempt == 1 else "success")]
            return [run(10, "2026-12-10T10:00:00Z", attempt=2),
                    run(11, "2026-12-10T10:00:00Z", attempt=2, sha="c")], get
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            rc = ra.main(["--repos", "x"], source=src)
        self.assertEqual(rc, 0)
        self.assertIn("WARNING: x: skipped 1 runs after fetch errors", err.getvalue())
        self.assertIn("1 reruns", out.getvalue())

    def test_info_line_printed_before_job_fetch(self):
        seen = []

        def src(repo, days):
            def get(r, attempt):
                seen.append(err.getvalue())
                return [job("t", "failure")]
            return [run(1, "2026-12-10T10:00:00Z", attempt=2),
                    run(2, "2026-12-10T10:00:00Z")], get
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(err):
            ra.main(["--repos", "x"], source=src)
        self.assertTrue(seen)
        self.assertIn("INFO: x: 2 runs, 1 reruns", seen[0])

    def test_gh_failure_raises(self):
        from unittest import mock
        fail = mock.Mock(returncode=1, stdout="", stderr="no auth")
        with mock.patch.object(ra.subprocess, "run", return_value=fail):
            with self.assertRaises(ra.FetchError):
                ra.gh("repos/tuna-os/x/actions/runs")


BOT = {"login": "github-actions[bot]", "type": "Bot"}
PERSON = {"login": "alice", "type": "User"}


class RerunDetail(unittest.TestCase):
    """Per-run detail lines: attempts, actors and every attempt pair."""

    def report(self, concls, actors, bad_jobs=()):
        """Audit one run. concls: conclusion of job t per attempt;
        actors: {attempt: triggering_actor}, absent = fetch fails."""
        def src(repo, days):
            def get(r, attempt):
                if attempt in bad_jobs:
                    raise ra.FetchError("502")
                return [job("t", concls[attempt - 1], attempt)]

            def get_attempt(r, attempt):
                if attempt not in actors:
                    raise ra.FetchError("404")
                return {"run_attempt": attempt, "triggering_actor": actors[attempt]}
            return [run(10, "2026-12-10T10:00:00Z", attempt=len(concls))], get, get_attempt
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(ra.main(["--repos", "x"], source=src), 0)
        return out.getvalue(), err.getvalue()

    def test_two_attempts_by_bot(self):
        out, err = self.report(["failure", "success"], {2: BOT})
        self.assertIn("    run 10: 2 attempts; #2 by github-actions[bot] (auto): "
                      "flake-recovered\n", out)
        self.assertIn("  rerun automatically more than once: 0 runs\n", out)
        self.assertIn("  with a deterministic-red rerun in any attempt: 0 runs\n", out)
        self.assertNotIn("incomplete", out)
        self.assertNotIn("WARNING", err)

    def test_three_attempts_by_bot(self):
        app = {"login": "retry-app", "type": "Bot"}
        out, _ = self.report(["failure", "cancelled", "success"], {2: BOT, 3: app})
        self.assertIn("run 10: 3 attempts; #2 by github-actions[bot] (auto): other; "
                      "#3 by retry-app (auto): other\n", out)
        self.assertIn("  rerun automatically more than once: 1 runs (10)\n", out)

    def test_manual_rerun_by_person(self):
        out, _ = self.report(["failure", "failure", "failure"], {2: PERSON, 3: BOT})
        self.assertIn("#2 by alice (manual): deterministic-red; "
                      "#3 by github-actions[bot] (auto): deterministic-red\n", out)
        self.assertIn("  rerun automatically more than once: 0 runs\n", out)

    def test_fail_fail_pass_has_deterministic_red(self):
        out, _ = self.report(["failure", "failure", "success"], {2: PERSON, 3: PERSON})
        self.assertIn("#2 by alice (manual): deterministic-red; "
                      "#3 by alice (manual): flake-recovered\n", out)
        self.assertIn("  with a deterministic-red rerun in any attempt: 1 runs (10)\n", out)
        # The summary line and total still compare only the last two attempts.
        self.assertIn("  ci: 1 runs; 1 reruns (deterministic-red 0 / 0.0 min, "
                      "flake-recovered 1 / 3.0 min, other 0)", out)
        self.assertIn("deterministic-red reruns total: 0", out)

    def test_failed_actor_fetch_keeps_run(self):
        for actors in ({}, {2: None}):
            with self.subTest(actors=actors):
                out, err = self.report(["failure", "failure"], actors)
                self.assertIn("  ci: 1 runs; 1 reruns (deterministic-red 1 / 2.0 min", out)
                self.assertIn("run 10: 2 attempts; #2 by unknown: deterministic-red\n", out)
                self.assertIn("  incomplete rerun detail (unknown above): 1 runs (10)\n", out)
                self.assertIn("WARNING: x: run 10 attempt 2: actor unknown", err)

    def test_failed_early_jobs_fetch_keeps_run(self):
        out, err = self.report(["failure", "failure", "success"],
                               {2: BOT, 3: BOT}, bad_jobs=(1,))
        self.assertIn("  ci: 1 runs; 1 reruns", out)
        self.assertIn("#2 by github-actions[bot] (auto): unknown; "
                      "#3 by github-actions[bot] (auto): flake-recovered\n", out)
        self.assertIn("incomplete rerun detail (unknown above): 1 runs (10)\n", out)
        self.assertIn("WARNING: x: run 10 attempt 2: category unknown", err)
        self.assertNotIn("skipped", err)

    def test_skipped_run_still_listed(self):
        out, err = self.report(["failure", "success"], {2: BOT}, bad_jobs=(2,))
        self.assertIn("  ci: 1 runs; 0 reruns", out)
        self.assertIn("run 10: 2 attempts; #2 by github-actions[bot] (auto): unknown\n", out)
        self.assertIn("skipped 1 runs", err)

    def test_live_attempt_path(self):
        from unittest import mock
        with mock.patch.object(ra, "gh", return_value={}) as gh:
            ra.live_attempt("x")({"id": 10}, 2)
        gh.assert_called_once_with("repos/tuna-os/x/actions/runs/10/attempts/2")

    def test_offline_attempt_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "x"
            p.mkdir()
            (p / "attempt-10-2.json").write_text(json.dumps({"triggering_actor": BOT}))
            get_attempt = ra.dir_source(pathlib.Path(d), "x")[2]
            self.assertEqual(get_attempt({"id": 10}, 2)["triggering_actor"], BOT)
            with self.assertRaises(ra.FetchError):
                get_attempt({"id": 10}, 3)


class GhRetry(unittest.TestCase):
    def _gh(self, results):
        from unittest import mock
        m = mock.Mock(side_effect=results)
        with mock.patch.object(ra.subprocess, "run", m), \
                mock.patch.object(ra.time, "sleep") as sl:
            try:
                out = ra.gh("p")
            except ra.FetchError as e:
                out = e
        return out, m.call_count, sl.call_count

    def test_502_then_success(self):
        from unittest import mock
        bad = mock.Mock(returncode=1, stdout="", stderr="gh: HTTP 502")
        ok = mock.Mock(returncode=0, stdout='{"a": 1}', stderr="")
        out, calls, sleeps = self._gh([bad, ok])
        self.assertEqual((out, calls, sleeps), ({"a": 1}, 2, 1))

    def test_persistent_502_raises_after_retries(self):
        from unittest import mock
        bad = mock.Mock(returncode=1, stdout="", stderr="HTTP 502")
        out, calls, _ = self._gh([bad] * 4)
        self.assertIsInstance(out, ra.FetchError)
        self.assertEqual(calls, 4)

    def test_4xx_not_retried(self):
        from unittest import mock
        bad = mock.Mock(returncode=1, stdout="", stderr="HTTP 404")
        out, calls, sleeps = self._gh([bad])
        self.assertIsInstance(out, ra.FetchError)
        self.assertEqual((calls, sleeps), (1, 0))


class LiveRuns(unittest.TestCase):
    def test_per_day_split_dedups(self):
        from unittest import mock
        urls = []

        def fake(path):
            urls.append(path)
            return {"workflow_runs": [{"id": 1}, {"id": len(urls) + 100}]}
        with mock.patch.object(ra, "gh", fake):
            runs = ra.live_runs("x", 2)
        self.assertEqual(len(urls), 3)
        self.assertTrue(all("created=20" in u and "%3E" not in u for u in urls))
        self.assertEqual(sorted(r["id"] for r in runs), [1, 101, 102, 103])


if __name__ == "__main__":
    unittest.main()
