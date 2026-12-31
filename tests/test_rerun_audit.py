import contextlib, importlib.util, io, json, pathlib, tempfile, unittest
import datetime as dt
import urllib.parse
from unittest import mock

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


class LiveOverlayFanOut(unittest.TestCase):
    """tuna-os/tunaos#6540: one run title per cell (issue #254)."""
    A = "Live Overlay yellowfin:gnome sha256:aaa"
    B = "Live Overlay yellowfin:kde sha256:bbb"

    PATH = ".github/workflows/live-overlay.yml"

    def cell(self, id, hour, title, concl="failure", name="Live Overlay Artifacts",
             path=PATH, **kw):
        kw.setdefault("event", "workflow_dispatch")
        r = run(id, f"2027-01-01T{hour:02d}:00:00Z", concl=concl, **kw)
        return {**r, "name": name, "display_title": title, "path": path}

    def pairs(self, runs):
        return [(r["id"], f["id"]) for r, f in ra.find_dispatch_retries(runs)]

    def test_same_title_is_retry(self):
        runs = [self.cell(1, 10, self.A), self.cell(2, 11, self.A, "success")]
        self.assertEqual(self.pairs(runs), [(2, 1)])

    def test_different_title_is_fan_out(self):
        runs = [self.cell(1, 10, self.A), self.cell(2, 11, self.B, "success")]
        self.assertEqual(self.pairs(runs), [])

    def test_matches_earlier_failure_of_same_cell(self):
        runs = [self.cell(1, 9, self.A), self.cell(2, 10, self.B),
                self.cell(3, 11, self.A)]
        self.assertEqual(self.pairs(runs), [(3, 1)])

    def test_title_without_cell_keeps_old_counting(self):
        runs = [self.cell(1, 10, "Live Overlay Artifacts"),
                self.cell(2, 11, "Live Overlay Artifacts")]
        self.assertEqual(self.pairs(runs), [(2, 1)])

    def test_other_workflow_titles_ignored(self):
        ci = {"name": "ci", "path": ".github/workflows/ci.yml"}
        for a, b in (("fix: a", "fix: b"), (self.A, self.B)):
            with self.subTest(titles=(a, b)):
                runs = [self.cell(1, 10, a, **ci), self.cell(2, 11, b, **ci)]
                self.assertEqual(self.pairs(runs), [(2, 1)])
                self.assertEqual(list(ra.audit_repo(runs, lambda r, n: [])), ["ci"])

    def test_cells_report_as_one_workflow(self):
        # The API returns the run title as `name` when run-name is set.
        runs = [self.cell(1, 10, self.A, name=self.A),
                self.cell(2, 11, self.B, name=self.B),
                self.cell(3, 12, self.A, name=self.A)]
        stats = ra.audit_repo(runs, lambda r, n: [job("b", "success", 3)])
        self.assertEqual(list(stats), ["Live Overlay Artifacts"])
        s = stats["Live Overlay Artifacts"]
        self.assertEqual((s["runs"], s["retries"], s["retry_min"]), (3, 1, 3.0))

    def test_every_title_form_reports_as_one_workflow(self):
        titles = ["Live Overlay drift check 1", "Live Overlay drift check 2",
                  "Live Overlay all:all", self.A, "Live Overlay Artifacts",
                  "Merge pull request #1 from tuna-os/x"]
        runs = [self.cell(i, i, t, name=t, event="schedule", attempt=2)
                for i, t in enumerate(titles, 1)]
        stats = ra.audit_repo(
            runs, lambda r, n: [job("gen", "failure" if n == 1 else "success", 3)])
        self.assertEqual(list(stats), ["Live Overlay Artifacts"])
        s = stats["Live Overlay Artifacts"]
        self.assertEqual((s["runs"], s["reruns"]), (6, 6))
        self.assertEqual(ra.flake_candidates(stats),
                         [(("Live Overlay Artifacts", "gen"), 6)])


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


def capped_api(created_times, urls):
    """Fake runs-list API: inclusive `created=A..B`, 100 per page, and no
    more than 1000 results per query."""
    def get(path):
        urls.append(path)
        q = urllib.parse.parse_qs(path.split("?", 1)[1])
        lo, hi = map(ra.ts, q["created"][0].split(".."))
        hit = [{"id": i} for i, t in enumerate(created_times) if lo <= t <= hi]
        page = int(q["page"][0])
        return {"total_count": len(hit),
                "workflow_runs": hit[:1000][100 * (page - 1):100 * page]}
    return get


class LiveRuns(unittest.TestCase):
    START = ra.ts("2026-12-23T00:00:00Z")
    END = ra.ts("2026-12-24T06:00:00Z")

    def fetch(self, times, start=START, end=END, total=True):
        urls = []
        api = capped_api(times, urls)

        def fake(path):
            d = api(path)
            if not total:
                del d["total_count"]
            return d
        with mock.patch.object(ra, "gh", fake), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            runs = ra.live_runs("x", start, end)
        return sorted(r["id"] for r in runs), urls, err.getvalue()

    def test_day_over_cap_is_split_and_complete(self):
        times = [self.START + dt.timedelta(seconds=30 * i) for i in range(2500)]
        for total in (True, False):
            with self.subTest(total_count=total):
                ids, _, err = self.fetch(times, total=total)
                self.assertEqual(ids, list(range(2500)))
                self.assertNotIn("truncated", err)

    def test_queries_stay_inside_window(self):
        times = [self.START - dt.timedelta(seconds=1), self.START,
                 self.END, self.END + dt.timedelta(seconds=1)]
        ids, urls, _ = self.fetch(times)
        self.assertEqual(ids, [1, 2])
        self.assertEqual(len(urls), 2)  # one per UTC day

    def test_single_second_over_cap_warns(self):
        ids, _, err = self.fetch([self.START] * 1001, end=self.START)
        self.assertEqual(len(ids), 1000)
        self.assertIn("slice truncated", err)

    def test_report_states_window(self):
        now = ra.ts("2026-12-31T06:01:04Z")
        self.assertEqual(ra.window(7, now), (ra.ts("2026-12-24T00:00:00Z"), now))
        out = io.StringIO()
        with mock.patch.object(ra, "gh", return_value={}), \
                mock.patch.object(ra, "utcnow", return_value=now), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ra.main(["--repos", "x"]), 0)
        self.assertIn("window: 2026-12-24T00:00:00Z to 2026-12-31T06:01:04Z", out.getvalue())

if __name__ == "__main__":
    unittest.main()
