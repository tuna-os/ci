"""PaC check-run measurement (issue #67 follow-up): offline fixtures only."""
import contextlib
import importlib.util
import io
import json
import pathlib
import re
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
        self.assertFalse(pm.is_timeout(check(conclusion="failure", summary="step timed out")))
        self.assertFalse(pm.is_timeout(check(conclusion="failure", summary="Timeout waiting")))
        self.assertFalse(pm.is_timeout(check(conclusion="failure", title="build failed",
                                             summary="exit code 1")))
        self.assertFalse(pm.is_timeout(check(conclusion="success")))

    def test_pac_wording_for_pipelinerun_timeout(self):
        for text in ('PipelineRun "x" failed to finish within "1h0m0s"',
                     "PipelineRun x exceeded its timeout of 1h0m0s",
                     "PipelineRun x timed out", "Reason: PipelineRunTimeout"):
            self.assertTrue(pm.is_timeout(check(conclusion="failure", summary=text)), text)

    def test_text_only_counts_on_failure(self):
        text = "PipelineRunTimeout; timeout: 1h0m0s"
        self.assertFalse(pm.is_timeout(check(conclusion="success", summary=text)))
        self.assertFalse(pm.is_timeout(check(conclusion="cancelled", summary=text)))
        self.assertFalse(pm.is_timeout(check(conclusion="success",
                                             summary="timeout: 1h0m0s")))
        self.assertFalse(pm.is_timeout(check(conclusion=None, summary=text)))

    def test_log_excerpt_mentioning_timeout_is_a_build_failure(self):
        for text in ("npm ERR! network connection timeout",
                     "curl: (28) Operation timed out after 30000 ms",
                     "step build: request timeout while pulling"):
            self.assertFalse(pm.is_timeout(check(conclusion="failure", title="Failed",
                                                 summary=text)), text)
        s = pm.summarize_checks([check(conclusion="failure",
                                       summary="npm ERR! network connection timeout")],
                                START, END)
        self.assertEqual((s["finished"], s["timeouts"]), (1, 0))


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


def commit(sha, when):
    return {"sha": sha, "commit": {"committer": {"date": when}}}


def pull(number, updated, head, created="2026-12-20T00:00:00Z"):
    return {"number": number, "updated_at": updated, "created_at": created,
            "head": {"sha": head}}


class PagedApi(pm.Api):
    """Api whose get() serves canned pages and records the paths asked."""

    def __init__(self, pages):
        super().__init__()
        self.pages_served = list(pages)
        self.paths = []

    def get(self, path):
        self.paths.append(path)
        return self.pages_served.pop(0)


class ListPulls(unittest.TestCase):
    def test_single_short_page_stops(self):
        api = PagedApi([[pull(1, "2026-12-21T01:00:00Z", "a")]])
        self.assertEqual(len(api.list_pulls("o", "r", START)), 1)
        self.assertEqual(len(api.paths), 1)

    def test_paginates_until_a_page_predates_start(self):
        full = [pull(i, "2026-12-21T01:00:00Z", f"s{i}") for i in range(pm.PER_PAGE)]
        old = [pull(1000 + i, "2026-12-20T01:00:00Z", f"o{i}") for i in range(pm.PER_PAGE)]
        api = PagedApi([full, old, [pull(9, "2026-12-01T00:00:00Z", "never")]])
        pulls = api.list_pulls("o", "r", START)
        self.assertEqual(len(pulls), 2 * pm.PER_PAGE)
        self.assertEqual(len(api.paths), 2)
        self.assertIn("page=2", api.paths[1])

    def test_continues_while_full_pages_stay_in_window(self):
        full = [pull(i, "2026-12-21T01:00:00Z", f"s{i}") for i in range(pm.PER_PAGE)]
        api = PagedApi([full, [pull(500, "2026-12-21T00:30:00Z", "x")]])
        self.assertEqual(len(api.list_pulls("o", "r", START)), pm.PER_PAGE + 1)
        self.assertEqual(len(api.paths), 2)

    def test_non_list_response_is_a_read_error(self):
        with self.assertRaises(pm.ReadError):
            PagedApi([{"message": "Not Found"}]).list_pulls("o", "r", START)


class PrsToScan(unittest.TestCase):
    def test_needs_activity_since_start_and_creation_before_end(self):
        pulls = [
            pull(1, "2026-12-21T05:00:00Z", "a"),
            pull(2, "2026-12-20T05:00:00Z", "b"),
            pull(3, "2026-12-25T05:00:00Z", "c", created="2026-12-21T23:00:00Z"),
            pull(4, "2026-12-25T05:00:00Z", "d", created="2026-12-22T00:00:00Z"),
            {"updated_at": "2026-12-21T05:00:00Z", "created_at": "2026-12-20T00:00:00Z"},
            pull(6, None, "f"),
        ]
        self.assertEqual([p["number"] for p in pm.prs_to_scan(pulls, START, END)], [1, 3])


class FakeRepoApi:
    """Canned repo reader for collect_repo / main; may raise per endpoint."""

    def __init__(self, commits=(), pulls=(), pr_commits=None, runs=None,
                 fail_pr=(), fail_sha=(), budget_after_sha=None, fail_meta=False,
                 budget_pr=(), repo_limit=None, list_budget=()):
        self.commits, self.pulls = list(commits), list(pulls)
        self.pr_commits_map = pr_commits or {}
        self.runs = runs or {}
        self.fail_pr, self.fail_sha = set(fail_pr), set(fail_sha)
        self.budget_after_sha = budget_after_sha
        self.fail_meta = fail_meta
        self.budget_pr = set(budget_pr)
        self.repo_limit = repo_limit
        self.list_budget = set(list_budget)
        self.pr_pages = None
        self.calls = 0
        self.checked = []

    @property
    def repo_calls(self):
        return self.calls

    def get(self, path):
        if self.fail_meta:
            raise pm.ReadError(f"gh api {path}: 404")
        return {"default_branch": "main"}

    def list_commits(self, org, repo, branch, start, end):
        if "commits" in self.list_budget:
            err = pm.BudgetExhausted("API call cap reached (1)")
            err.partial = self.commits
            raise err
        return self.commits

    def list_pulls(self, org, repo, start, max_pages=None):
        self.pr_pages = max_pages
        if "pulls" in self.list_budget:
            err = pm.BudgetExhausted("API call cap reached (1)")
            err.partial = self.pulls[:1]
            raise err
        return self.pulls

    def pr_commits(self, org, repo, number):
        self.calls += 1
        if number in self.budget_pr:
            raise pm.BudgetExhausted("API call cap reached (1)")
        if number in self.fail_pr:
            raise pm.ReadError(f"pr {number}")
        return self.pr_commits_map.get(number, [])

    def check_runs(self, org, repo, sha):
        if sha in self.fail_sha:
            raise pm.ReadError(f"sha {sha}")
        if sha == self.budget_after_sha:
            raise pm.BudgetExhausted("API call cap reached (1)")
        self.checked.append(sha)
        return self.runs.get(sha, [])


def pac(id_, **kw):
    c = check(**kw)
    c["id"] = id_
    return c


class CollectRepo(unittest.TestCase):
    def collect(self, api, cap=200):
        return pm.collect_repo(api, "o", "r", START, END, cap)

    def test_collects_default_branch_pr_commits_and_heads_without_duplicates(self):
        api = FakeRepoApi(
            commits=[commit("m1", "2026-12-21T01:00:00Z"),
                     commit("old", "2026-12-20T01:00:00Z")],
            pulls=[pull(7, "2026-12-21T09:00:00Z", "h7")],
            pr_commits={7: [commit("p1", "2026-12-21T02:00:00Z"),
                            commit("m1", "2026-12-21T01:00:00Z"),
                            commit("before", "2026-12-19T02:00:00Z")]},
            runs={"m1": [pac(1), {"name": "ci / build", "app": {"name": "Actions"}}],
                  "p1": [pac(2), pac(1)],
                  "h7": [pac(3)]})
        out = self.collect(api)
        self.assertEqual(api.checked, ["h7", "p1", "m1"])
        self.assertEqual(sorted(c["id"] for c in out["checks"]), [1, 2, 3])
        info = out["info"]
        self.assertEqual((info["default_branch"], info["prs_scanned"],
                          info["pr_heads_in_window"], info["shas_to_check"],
                          info["shas_checked"], info["check_runs"]),
                         ("main", 1, 1, 3, 3, 3))
        self.assertFalse(info["commits_capped"])
        self.assertEqual(info["read_errors"], [])

    def test_cap_sets_commits_capped_and_limits_reads(self):
        api = FakeRepoApi(commits=[commit(f"c{i}", "2026-12-21T01:00:00Z") for i in range(5)])
        out = self.collect(api, cap=2)
        self.assertTrue(out["info"]["commits_capped"])
        self.assertEqual(out["info"]["shas_to_check"], 5)
        self.assertEqual(api.checked, ["c0", "c1"])

    def test_cap_keeps_pr_head_and_pr_commit_before_default_branch_commits(self):
        api = FakeRepoApi(
            commits=[commit("m1", "2026-12-21T01:00:00Z")],
            pulls=[pull(7, "2026-12-21T09:00:00Z", "h7")],
            pr_commits={7: [commit("p1", "2026-12-21T02:00:00Z")]})
        out = self.collect(api, cap=2)
        self.assertTrue(out["info"]["commits_capped"])
        self.assertEqual(sorted(api.checked), ["h7", "p1"])

    def test_round_robin_interleaves_heads_pr_commits_default_and_dedupes(self):
        got = pm.round_robin_shas(["h1", "h2"], ["p1", "p2", "p3", "h1"], ["m1", "m2"])
        self.assertEqual(got, ["h1", "p1", "m1", "h2", "p2", "m2", "p3"])
        self.assertEqual(pm.round_robin_shas([], [], []), [])

    def test_unreadable_pr_and_sha_are_recorded_and_the_rest_kept(self):
        api = FakeRepoApi(
            commits=[commit("bad", "2026-12-21T01:00:00Z"),
                     commit("good", "2026-12-21T02:00:00Z")],
            pulls=[pull(1, "2026-12-21T09:00:00Z", "h1"),
                   pull(2, "2026-12-21T09:00:00Z", "h2")],
            pr_commits={2: [commit("p2", "2026-12-21T03:00:00Z")]},
            runs={"good": [pac(1)], "p2": [pac(2)]},
            fail_pr={1}, fail_sha={"bad", "h1", "h2"})
        out = self.collect(api)
        info = out["info"]
        self.assertEqual(sorted(c["id"] for c in out["checks"]), [1, 2])
        self.assertEqual(len(info["read_errors"]), 4)
        self.assertIn("pr 1", info["read_errors"])
        self.assertIn("sha bad", info["read_errors"])
        self.assertEqual(info["shas_checked"], 2)

    def test_budget_exhausted_keeps_checks_already_collected(self):
        api = FakeRepoApi(
            commits=[commit("a", "2026-12-21T01:00:00Z"),
                     commit("b", "2026-12-21T02:00:00Z"),
                     commit("c", "2026-12-21T03:00:00Z")],
            runs={"a": [pac(1)], "c": [pac(3)]}, budget_after_sha="b")
        out = self.collect(api)
        self.assertEqual([c["id"] for c in out["checks"]], [1])
        self.assertEqual(out["info"]["check_runs"], 1)
        self.assertIn("API call cap", out["info"]["budget_exhausted"])

    def test_unreadable_repo_raises(self):
        with self.assertRaises(pm.ReadError):
            self.collect(FakeRepoApi(fail_meta=True))

    def test_budget_exhausted_in_pr_loop_still_checks_the_known_shas(self):
        api = FakeRepoApi(
            commits=[commit("m1", "2026-12-21T01:00:00Z")],
            pulls=[pull(1, "2026-12-21T09:00:00Z", "h1"),
                   pull(2, "2026-12-21T09:00:00Z", "h2")],
            pr_commits={1: [commit("p1", "2026-12-21T02:00:00Z")]},
            runs={"m1": [pac(1)], "p1": [pac(2)], "h1": [pac(3)], "h2": [pac(4)]},
            budget_pr={2})
        out = self.collect(api)
        info = out["info"]
        self.assertEqual(sorted(api.checked), ["h1", "h2", "m1", "p1"])
        self.assertEqual((info["shas_to_check"], info["shas_checked"], info["check_runs"]),
                         (4, 4, 4))
        self.assertIn("API call cap", info["budget_exhausted"])
        self.assertFalse(info["share_exhausted"])

    def test_budget_exhausted_listing_prs_still_checks_the_default_branch_shas(self):
        api = FakeRepoApi(
            commits=[commit("m1", "2026-12-21T01:00:00Z")],
            pulls=[pull(1, "2026-12-21T09:00:00Z", "h1"),
                   pull(2, "2026-12-21T09:00:00Z", "h2")],
            runs={"m1": [pac(1)]}, list_budget={"pulls"})
        info = self.collect(api)["info"]
        self.assertIn("m1", api.checked)
        self.assertIn("h1", api.checked)  # the PRs listed before the cap hit
        self.assertEqual((info["commits_listed"], info["shas_checked"],
                          info["check_runs"]), (1, 2, 1))
        self.assertIn("API call cap", info["budget_exhausted"])

    def test_budget_exhausted_listing_commits_keeps_the_partial_list(self):
        api = FakeRepoApi(
            commits=[commit("m1", "2026-12-21T01:00:00Z")],
            pulls=[pull(1, "2026-12-21T09:00:00Z", "h1")],
            runs={"m1": [pac(1)], "h1": [pac(2)]}, list_budget={"commits"})
        info = self.collect(api)["info"]
        self.assertEqual(sorted(api.checked), ["h1", "m1"])
        self.assertEqual((info["commits_listed"], info["check_runs"]), (1, 2))
        self.assertIn("API call cap", info["budget_exhausted"])

    def test_pr_listing_is_bounded_to_a_quarter_of_the_share(self):
        api = FakeRepoApi(repo_limit=9)
        self.collect(api)
        self.assertEqual(api.pr_pages, 2)
        api = FakeRepoApi(repo_limit=2)
        self.collect(api)
        self.assertEqual(api.pr_pages, 1)
        api = FakeRepoApi()
        self.collect(api)
        self.assertIsNone(api.pr_pages)

    def test_global_cap_outranks_an_earlier_share_hit(self):
        class Api(FakeRepoApi):
            def list_pulls(self, org, repo, start, max_pages=None):
                err = pm.RepoShareExhausted("PR listing stopped")
                err.partial = []
                raise err

            def check_runs(self, org, repo, sha):
                raise pm.BudgetExhausted("API call cap reached (1)")
        info = self.collect(Api(commits=[commit("m1", "2026-12-21T01:00:00Z")]))["info"]
        self.assertIn("API call cap", info["budget_exhausted"])
        self.assertFalse(info["share_exhausted"])

    def test_pr_scan_stops_at_half_of_the_repo_share(self):
        api = FakeRepoApi(
            commits=[commit("m1", "2026-12-21T01:00:00Z")],
            pulls=[pull(n, "2026-12-21T09:00:00Z", f"h{n}") for n in range(1, 9)],
            runs={"m1": [pac(1)]}, repo_limit=6)
        out = self.collect(api)
        info = out["info"]
        self.assertEqual((info["prs_scanned"], info["prs_skipped"]), (3, 5))
        self.assertEqual(len(api.checked), 9)
        self.assertEqual(info["shas_checked"], 9)


class MainContract(unittest.TestCase):
    ARGS = ["--since", "2026-12-21", "--until", "2026-12-21"]

    def run_main(self, apis, extra=(), repos=None):
        """Run main() with a repo->FakeRepoApi map; returns (rc, report, files)."""
        class Dispatch:
            calls = 0
            repo_limit = None
            repo_calls = 0

            def begin_repo(self, limit):
                pass

            def get(self, path):
                return apis[path.split("/")[2]].get(path)

            def __getattr__(self, name):
                def call(org, repo, *a, **kw):
                    return getattr(apis[repo], name)(org, repo, *a, **kw)
                return call

        repos = repos or ",".join(apis)
        with tempfile.TemporaryDirectory() as tmp:
            out, md = pathlib.Path(tmp) / "p.json", pathlib.Path(tmp) / "p.md"
            argv = ["--repos", repos, *self.ARGS, "--out", str(out),
                    "--markdown", str(md), *extra]
            with mock.patch.object(pm, "Api", lambda **kw: Dispatch()), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = pm.main(argv)
            report = json.loads(out.read_text()) if out.exists() else None
            return rc, report, (out.exists(), md.exists())

    def good(self):
        return FakeRepoApi(commits=[commit("a", "2026-12-21T01:00:00Z")],
                           runs={"a": [pac(1)]})

    def test_all_repos_readable_exits_0(self):
        rc, report, files = self.run_main({"a": self.good(), "b": self.good()})
        self.assertEqual(rc, 0)
        self.assertEqual(report["repos_read"], 2)
        self.assertFalse(report["partial"])
        self.assertEqual(files, (True, True))

    def test_some_repos_unreadable_exits_2_with_repos_read_positive(self):
        rc, report, _ = self.run_main({"a": self.good(), "b": FakeRepoApi(fail_meta=True)})
        self.assertEqual(rc, 2)
        self.assertEqual(report["repos_read"], 1)
        self.assertTrue(report["partial"])
        self.assertIn("error", report["repos"]["b"])
        self.assertEqual(report["windows"]["all"]["finished"], 1)

    def test_no_repo_readable_exits_2_with_repos_read_zero(self):
        rc, report, files = self.run_main({"a": FakeRepoApi(fail_meta=True)})
        self.assertEqual(rc, 2)
        self.assertEqual(report["repos_read"], 0)
        self.assertEqual(files, (True, True))

    def test_unreadable_commit_is_partial_but_repo_counts_as_read(self):
        api = FakeRepoApi(commits=[commit("a", "2026-12-21T01:00:00Z")], fail_sha={"a"})
        rc, report, _ = self.run_main({"a": api})
        self.assertEqual(rc, 2)
        self.assertEqual(report["repos_read"], 1)
        self.assertTrue(report["partial"])

    def test_cap_reached_lists_unattempted_repos(self):
        capped = FakeRepoApi(commits=[commit("a", "2026-12-21T01:00:00Z")],
                             runs={"a": [pac(1)]}, budget_after_sha="a")
        rc, report, _ = self.run_main({"a": capped, "b": self.good(), "c": self.good()})
        self.assertEqual(rc, 2)
        self.assertEqual(report["not_attempted"], ["b", "c"])
        self.assertEqual(report["partial_reason"], "API/time cap")
        self.assertEqual(report["repos_read"], 1)
        self.assertNotIn("b", report["repos"])

    def test_sha_cap_is_partial(self):
        api = FakeRepoApi(commits=[commit(f"c{i}", "2026-12-21T01:00:00Z") for i in range(3)])
        rc, report, _ = self.run_main({"a": api}, extra=["--max-commits-per-repo", "1"])
        self.assertEqual(rc, 2)
        self.assertEqual(report["capped_repos"], ["a"])
        self.assertEqual(report["partial_reason"], "SHA cap")

    def test_bad_arguments_exit_64_and_write_no_files(self):
        cases = [
            ["--since", "2026-12-22", "--until", "2026-12-21"],
            ["--since", "2026-12-21", "--until", "2026-12-21",
             "--split", "2026-12-25T00:00:00Z"],
            ["--since", "yesterday", "--until", "2026-12-21"],
            ["--until", "2026-12-21"],
        ]
        for case in cases:
            with tempfile.TemporaryDirectory() as tmp:
                out, md = pathlib.Path(tmp) / "p.json", pathlib.Path(tmp) / "p.md"
                with mock.patch.object(pm, "Api", side_effect=AssertionError("no API use")), \
                        contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        pm.main([*case, "--out", str(out), "--markdown", str(md)])
                self.assertEqual(cm.exception.code, 64, case)
                self.assertFalse(out.exists() or md.exists(), case)


class Defaults(unittest.TestCase):
    def test_default_caps(self):
        seen = {}

        def fake_api(**kw):
            seen.update(kw)
            return mock.Mock(calls=0)

        with mock.patch.object(pm, "Api", fake_api), \
                mock.patch.object(pm, "collect_repo",
                                  side_effect=pm.ReadError("x")) as collect, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            pm.main(["--repos", "a", "--since", "2026-12-21", "--until", "2026-12-21"])
        self.assertEqual(seen["max_calls"], 900)
        self.assertEqual(collect.call_args.args[5], 400)


class UnfinishedChecks(unittest.TestCase):
    BEFORE = (datetime(2026, 12, 20, tzinfo=timezone.utc), START)

    def test_unfinished_check_from_before_window_adds_nothing_to_after(self):
        orphan = check(conclusion=None, started="2026-12-20T10:00:00Z", completed=None)
        before = pm.summarize_checks([orphan], *self.BEFORE)
        after = pm.summarize_checks([orphan], START, END)
        self.assertEqual((before["peak_in_progress"], before["unfinished_in_progress"]), (1, 1))
        self.assertEqual((after["peak_in_progress"], after["mean_in_progress"],
                          after["unfinished_in_progress"]), (0, 0.0, 0))

    def test_unfinished_check_runs_to_end_of_its_own_window(self):
        running = check(conclusion=None, started="2026-12-21T12:00:00Z", completed=None)
        done = check(started="2026-12-21T13:00:00Z", completed="2026-12-21T14:00:00Z")
        s = pm.summarize_checks([running, done], START, END)
        self.assertEqual((s["peak_in_progress"], s["unfinished_in_progress"]), (2, 1))
        self.assertEqual(s["finished"], 1)

    def test_markdown_repo_line_reports_unfinished(self):
        orphan = check(conclusion=None, started="2026-12-21T12:00:00Z", completed=None)
        stats = pm.summarize_checks([orphan], START, END)
        info = {"default_branch": "main", "commits_listed": 0, "pr_heads_in_window": 0,
                "shas_checked": 0, "shas_to_check": 0, "commits_capped": False,
                "check_runs": 1, "budget_exhausted": None, "read_errors": []}
        summary = {"since": "2026-12-21", "until": "2026-12-21", "generated_at": "t",
                   "windows": {"all": stats}, "api_calls": 0, "partial": False,
                   "repos": {"r": {"info": info, "windows": {"all": stats}}}}
        self.assertIn("unfinished in progress", pm.markdown(summary))
        self.assertEqual(stats["unfinished_in_progress"], 1)


class RateLimit(unittest.TestCase):
    def failing_gh(self, stderr):
        return mock.patch.object(
            pm.subprocess, "run",
            return_value=mock.Mock(returncode=1, stdout="", stderr=stderr))

    def test_rate_limit_stderr_raises_budget_exhausted(self):
        with self.failing_gh("gh: API rate limit exceeded for installation (HTTP 403)"):
            with self.assertRaises(pm.BudgetExhausted):
                pm.Api().get("repos/o/r")

    def test_rate_limit_match_is_case_insensitive(self):
        with self.failing_gh("secondary RATE LIMIT hit"):
            with self.assertRaises(pm.BudgetExhausted):
                pm.Api().get("repos/o/r")

    def test_other_failures_stay_read_errors(self):
        with self.failing_gh("gh: Not Found (HTTP 404)"):
            with self.assertRaises(pm.ReadError):
                pm.Api().get("repos/o/r")

    def test_main_lists_remaining_repos_as_not_attempted(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "p.json"
            with self.failing_gh("API rate limit exceeded"), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = pm.main(["--repos", "a,b,c", "--since", "2026-12-21",
                              "--until", "2026-12-21", "--out", str(out)])
            report = json.loads(out.read_text())
        self.assertEqual(rc, 2)
        self.assertEqual(report["not_attempted"], ["b", "c"])
        self.assertEqual(report["partial_reason"], "API/time cap")
        self.assertEqual(report["repos"]["a"]["info"]["read_errors"], [])
        self.assertIn("rate limit", report["repos"]["a"]["info"]["budget_exhausted"])


class ListingCapHit(unittest.TestCase):
    def test_pages_keeps_the_pages_read_before_a_cap_hit(self):
        full = [{"n": i} for i in range(pm.PER_PAGE)]
        api = pm.Api()
        with mock.patch.object(api, "get", side_effect=[
                full, pm.BudgetExhausted("API call cap reached (1)")]):
            with self.assertRaises(pm.BudgetExhausted) as cm:
                api.pages("repos/o/r/commits")
        self.assertEqual(cm.exception.partial, full)

    def test_list_pulls_keeps_the_pages_read_before_a_cap_hit(self):
        full = [pull(i, "2026-12-21T01:00:00Z", f"s{i}") for i in range(pm.PER_PAGE)]
        api = pm.Api()
        with mock.patch.object(api, "get", side_effect=[
                full, pm.BudgetExhausted("API call cap reached (1)")]):
            with self.assertRaises(pm.BudgetExhausted) as cm:
                api.list_pulls("o", "r", START)
        self.assertEqual(cm.exception.partial, full)

    def test_list_pulls_stops_at_max_pages_with_the_partial_list(self):
        full = [pull(i, "2026-12-21T01:00:00Z", f"s{i}") for i in range(pm.PER_PAGE)]
        api = PagedApi([full, full, full])
        with self.assertRaises(pm.RepoShareExhausted) as cm:
            api.list_pulls("o", "r", START, max_pages=2)
        self.assertEqual(len(cm.exception.partial), 2 * pm.PER_PAGE)
        self.assertEqual(len(api.paths), 2)

    def test_pr_heavy_repo_still_reads_check_runs_with_the_real_api(self):
        """100 PRs per page, all newer than the window start, share of 8."""
        paths = []

        def fake_gh(args, **kw):
            path = args[2]
            paths.append(path)
            if re.fullmatch(r"repos/[^/]+/[^/?]+", path):
                body = {"default_branch": "main"}
            elif "/check-runs" in path:
                body = {"check_runs": []}
            elif "/pulls?" in path:
                page = int(re.search(r"page=(\d+)", path).group(1))
                body = [pull(page * 1000 + i, "2026-12-21T09:00:00Z",
                             f"h{page}-{i}") for i in range(pm.PER_PAGE)]
            elif "/commits?" in path:
                body = [commit("m1", "2026-12-21T01:00:00Z")]
            else:
                body = []
            return mock.Mock(returncode=0, stdout=json.dumps(body), stderr="")

        with mock.patch.object(pm.subprocess, "run", side_effect=fake_gh):
            api = pm.Api(max_calls=100)
            api.begin_repo(8)
            info = pm.collect_repo(api, "o", "r", START, END, 400)["info"]
        self.assertEqual(sum("/pulls?" in p for p in paths), 2)
        self.assertGreater(info["shas_checked"], 0)
        self.assertTrue(any("/commits/m1/check-runs" in p for p in paths))
        self.assertTrue(info["share_exhausted"])


class RepoShare(unittest.TestCase):
    @staticmethod
    def fake_gh(args, **kw):
        path = args[2]
        body = ('{"default_branch": "main"}'
                if re.fullmatch(r"repos/[^/]+/[^/?]+", path) else "[]")
        return mock.Mock(returncode=0, stdout=body, stderr="")

    def test_api_stops_a_repo_at_its_share_with_a_distinct_error(self):
        with mock.patch.object(pm.subprocess, "run", side_effect=self.fake_gh):
            api = pm.Api(max_calls=10)
            api.repo_limit = 2
            api.get("repos/o/r")
            api.get("repos/o/r/pulls")
            with self.assertRaises(pm.RepoShareExhausted) as cm:
                api.get("repos/o/r/commits")
            self.assertIsInstance(cm.exception, pm.BudgetExhausted)
            self.assertEqual(api.calls, 2)

    def test_main_gives_every_repo_an_equal_share_so_none_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "p.json"
            with mock.patch.object(pm.subprocess, "run", side_effect=self.fake_gh), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = pm.main(["--repos", "a,b,c", "--since", "2026-12-21",
                              "--until", "2026-12-21", "--max-api-calls", "6",
                              "--out", str(out)])
            report = json.loads(out.read_text())
        self.assertEqual(rc, 2)
        self.assertNotIn("not_attempted", report)
        self.assertEqual(sorted(report["repos"]), ["a", "b", "c"])
        self.assertEqual(report["repos_read"], 3)
        self.assertEqual(report["api_calls"], 6)
        self.assertEqual(report["partial_reason"], "per-repo API share")
        self.assertTrue(all(d["info"]["share_exhausted"] for d in report["repos"].values()))

    def test_aggregate_names_the_repos_it_covers(self):
        good = FakeRepoApi(commits=[commit("a", "2026-12-21T01:00:00Z")], runs={"a": [pac(1)]})
        rc, report, _ = MainContract().run_main({"a": good, "b": FakeRepoApi(fail_meta=True)})
        self.assertEqual(report["aggregate_repos"], ["a"])
        self.assertEqual(report["repos_requested"], ["a", "b"])

    def test_markdown_labels_a_partial_aggregate(self):
        stats = pm.summarize_checks([], START, END)
        summary = {"since": "s", "until": "u", "generated_at": "t",
                   "windows": {"all": stats}, "api_calls": 0, "partial": True,
                   "aggregate_repos": ["a"], "repos_requested": ["a", "b", "c"],
                   "not_attempted": ["b", "c"], "repos": {}}
        self.assertIn("Totals cover 1 of 3 repos (a)", pm.markdown(summary))

    def test_pr_scan_prefers_prs_updated_in_the_window(self):
        api = FakeRepoApi(
            pulls=[pull(1, "2026-12-25T09:00:00Z", "late"),
                   pull(2, "2026-12-21T09:00:00Z", "in")],
            pr_commits={2: [commit("p2", "2026-12-21T02:00:00Z")]},
            repo_limit=2)
        out = pm.collect_repo(api, "o", "r", START, END, 200)
        self.assertEqual(out["info"]["prs_scanned"], 1)
        self.assertIn("p2", api.checked)

    def test_repo_names_that_could_change_the_api_path_are_rejected(self):
        for bad in ("../x", "a/b", "a?b", ".."):
            with mock.patch.object(pm, "Api", side_effect=AssertionError("no API use")), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    pm.main(["--repos", bad, "--since", "2026-12-21",
                             "--until", "2026-12-21"])
            self.assertEqual(cm.exception.code, 64, bad)


class PartialResults(unittest.TestCase):
    def test_unreadable_repo_exits_2_and_writes_partial_json(self):
        class FailingApi:
            def __init__(self, **kwargs):
                self.calls = 0

            def begin_repo(self, limit):
                pass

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
