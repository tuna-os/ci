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

        def bad_jobs(repo, days):
            def get(run, attempt):
                raise ra.FetchError("jobs boom")
            return [run(10, "2026-12-10T10:00:00Z", attempt=2)], get
        for src in (bad_runs, bad_jobs):
            for extra in ([], ["--check"]):
                with contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()) as err:
                    rc = ra.main(["--repos", "x"] + extra, source=src)
                self.assertEqual(rc, 2)
                self.assertIn("ERROR: x", err.getvalue())

    def test_gh_failure_raises(self):
        from unittest import mock
        fail = mock.Mock(returncode=1, stdout="", stderr="no auth")
        with mock.patch.object(ra.subprocess, "run", return_value=fail):
            with self.assertRaises(ra.FetchError):
                ra.gh("repos/tuna-os/x/actions/runs")


if __name__ == "__main__":
    unittest.main()
