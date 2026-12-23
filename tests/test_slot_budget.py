import importlib.util, json, pathlib, tempfile, threading, unittest, contextlib, io

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "slot-budget.py"
_s = importlib.util.spec_from_file_location("slot_budget", _p)
sb = importlib.util.module_from_spec(_s)
_s.loader.exec_module(sb)


def j(start, end, repo="a", wf="ci", run=1, **kw):
    return {"repo": repo, "workflow": wf, "run_id": run,
            "started_at": f"2026-12-10T10:{start:02d}:00Z",
            "completed_at": f"2026-12-10T10:{end:02d}:00Z", **kw}


class Sweep(unittest.TestCase):
    def test_overlap(self):
        peak, t, _ = sb.sweep([j(0, 10), j(5, 15), j(20, 30)])
        self.assertEqual(peak, 2)
        self.assertEqual(t.minute, 5)

    def test_touching_not_overlapping(self):
        self.assertEqual(sb.sweep([j(0, 10), j(10, 20)])[0], 1)

    def test_nested(self):
        self.assertEqual(sb.sweep([j(0, 30), j(5, 25), j(10, 20)])[0], 3)

    def test_p95_time_weighted(self):
        # level 1 for 19 min, level 2 for 1 min -> p95 is 1
        self.assertEqual(sb.sweep([j(0, 20), j(19, 20)])[2], 1)
        self.assertEqual(sb.sweep([j(0, 20), j(5, 20)])[2], 2)

    def test_empty(self):
        self.assertEqual(sb.sweep([]), (0, None, 0))


class Defaults(unittest.TestCase):
    def test_tavern_is_in_default_repositories(self):
        self.assertIn("Tavern", sb.DEFAULT_REPOS.split(","))


class Annotations(unittest.TestCase):
    def test_notices_encode_lines_include_tavern_and_stay_under_cap(self):
        setup_timing = {
            f"repo/workflow-{i:02d}-" + "x" * 80: {
                "jobs": 2,
                "time_to_first_step_p50_min": 1.5,
                "job_duration_p50_min": 10.0,
                "setup_fraction_p50": 0.15,
            }
            for i in range(500)
        }
        setup_timing["repo/workflow%\nwith-newline"] = {
            "jobs": 1,
            "time_to_first_step_p50_min": 2.0,
            "job_duration_p50_min": 10.0,
            "setup_fraction_p50": 0.2,
        }
        setup_timing["repo/" + "%" * 10_000] = {
            "jobs": 1,
            "time_to_first_step_p50_min": 2.0,
            "job_duration_p50_min": 10.0,
            "setup_fraction_p50": 0.2,
        }
        report = {
            "repos": {
                "Tavern": {
                    "runs": 3,
                    "jobs_per_run_median": 2,
                    "jobs_per_run_p90": 4,
                    "hosted_min": 12.5,
                }
            },
            "org": {
                "cap": 180, "peak": 171, "peak_at": "2026-12-10T10:05:00+00:00",
                "p95": 84, "headroom": 9, "headroom_pct": 5.0,
                "p95_headroom": 96,
            },
            "setup_timing": setup_timing,
            "errors": ["partial results"],
            "partial_reason": None,
        }
        with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
            json.dump(report, f)
            f.flush()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = sb.main(["--annotations", f.name])

        self.assertEqual(rc, 0)
        notices = buf.getvalue().splitlines()
        self.assertLessEqual(len(notices), 8)
        for notice in notices:
            self.assertLessEqual(len(notice), sb.MAX_ANNOTATION_LENGTH)
        repos_notice = next(n for n in notices if "title=slot-budget repos" in n)
        self.assertIn("repo | runs | jobs/run median | jobs/run p90 "
                      "| hosted runner-min%0A", repos_notice)
        self.assertIn("Tavern | 3 | 2 | 4 | 12.5", repos_notice)
        setup_notices = [n for n in notices if "title=slot-budget setup timing" in n]
        self.assertGreater(len(setup_notices), 1)
        self.assertTrue(any("%25" in n and "%0A" in n for n in setup_notices))
        status_notice = next(n for n in notices if "title=slot-budget status" in n)
        self.assertRegex(status_notice, r"Run date: \d{4}-\d{2}-\d{2}")
        self.assertIn("partial: yes", status_notice)
        self.assertIn("truncated: yes", status_notice)
        self.assertIn("read errors (incl. truncation): 1", status_notice)
        self.assertIn("sampled repositories only, not org-wide", status_notice)
        self.assertIn("cap: 180; peak: 171 at 2026-12-10T10:05:00+00:00; "
                      "p95 (time-weighted): 84; "
                      "headroom at peak: 9 slots (5.0%25); "
                      "headroom at p95: 96 slots", status_notice)

    def test_missing_org_and_hosted_min_print_na(self):
        notices = sb.render_annotations({
            "repos": {"a": {"runs": 3, "jobs_per_run_median": 2,
                            "jobs_per_run_p90": 4}},
            "errors": [],
        }, run_date="2026-12-21")
        self.assertIn("a | 3 | 2 | 4 | n/a", notices[0])
        self.assertIn("read errors (incl. truncation): 0", notices[-1])
        self.assertIn("cap: n/a; peak: n/a at n/a; p95 (time-weighted): n/a; "
                      "headroom at peak: n/a slots (n/a%25); "
                      "headroom at p95: n/a slots", notices[-1])

    def test_no_jobs_prints_na_for_peak_time(self):
        notices = sb.render_annotations(sb.aggregate([]))
        self.assertIn("peak: 0 at n/a;", notices[-1])
        self.assertIn("read errors (incl. truncation): n/a", notices[-1])

    def test_missing_errors_key_is_not_reported_as_complete(self):
        status = sb.render_annotations(sb.aggregate([]))[-1]
        self.assertIn("partial: n/a; truncated: n/a;", status)


class WorkflowPermissions(unittest.TestCase):
    def test_report_artifact_does_not_grant_write_permissions(self):
        workflow = (pathlib.Path(__file__).resolve().parent.parent /
                    ".github" / "workflows" / "slot-budget.yml").read_text()
        self.assertIn("persist-credentials: false", workflow)
        self.assertIn("contents: read", workflow)
        self.assertNotIn("contents: write", workflow)
        self.assertNotIn("publish-slot-budget:", workflow)
        self.assertIn("actions/upload-artifact@", workflow)


class SelfHosted(unittest.TestCase):
    def test_excluded(self):
        jobs = [j(0, 10), j(0, 10, labels=["self-hosted", "linux"]),
                j(0, 10, runner_group_name="karnataka"),
                j(0, 10, runner_group_name="GitHub Actions", labels=["ubuntu-latest"])]
        self.assertEqual(sb.sweep(jobs)[0], 2)
        self.assertEqual(sb.aggregate(jobs)["org"]["jobs"], 2)
        self.assertEqual(sb.aggregate(jobs)["org"]["hosted_min"], 20.0)


class NeverRan(unittest.TestCase):
    """Jobs with no runner assigned (skipped, or cancelled while queued)."""

    def check_excluded(self, runner_id):
        ran = j(0, 10, runner_id=7)
        ghost = j(0, 59, runner_id=runner_id, time_to_first_step_min=1.0)
        only_ghost = j(0, 59, run=2, runner_id=runner_id)
        report = sb.aggregate([ran, ghost, only_ghost])
        org = report["org"]
        self.assertEqual((org["peak"], org["p95"]), (1, 1))
        self.assertEqual(org["hosted_min"], 10.0)
        self.assertEqual((org["runs"], org["jobs"]), (2, 1))
        self.assertEqual(org["jobs_per_run_median"], 0.5)
        self.assertEqual(org["jobs_per_run_p90"], 1)
        self.assertEqual(org["excluded_no_runner"], 2)
        self.assertEqual(report["setup_timing"], {})
        self.assertIn("excluded (no runner assigned): 2", sb.render(report))

    def test_null_runner_id_is_excluded(self):
        self.check_excluded(None)

    def test_zero_runner_id_is_excluded(self):
        self.check_excluded(0)

    def test_real_runner_id_is_counted(self):
        org = sb.aggregate([j(0, 10, runner_id=7), j(5, 15, runner_id=8)])["org"]
        self.assertEqual((org["peak"], org["jobs"], org["hosted_min"]), (2, 2, 20.0))
        self.assertEqual(org["excluded_no_runner"], 0)

    def test_record_without_runner_id_key_is_counted_as_before(self):
        org = sb.aggregate([j(0, 10), j(5, 15)])["org"]
        self.assertEqual((org["peak"], org["jobs"], org["hosted_min"]), (2, 2, 20.0))
        self.assertEqual(org["excluded_no_runner"], 0)

    def test_self_hosted_job_is_not_reported_as_excluded(self):
        org = sb.aggregate([j(0, 10, runner_id=None, labels=["self-hosted"])])["org"]
        self.assertEqual((org["jobs"], org["excluded_no_runner"]), (0, 0))

    def test_live_jobs_dumps_runner_id_and_conclusion(self):
        def fake_gh(path, budget_start=None, budget_minutes=0):
            if "/actions/runs?" in path:
                return {"workflow_runs": [{"id": 77, "name": "CI"}]}
            interval = {"started_at": "2026-12-10T10:00:00Z",
                        "completed_at": "2026-12-10T10:10:00Z"}
            return {"jobs": [
                {**interval, "runner_id": 7, "conclusion": "success"},
                {**interval, "runner_id": None, "conclusion": "cancelled"},
                {**interval, "runner_id": 0, "conclusion": "skipped"},
                interval]}

        original_gh, sb.gh = sb.gh, fake_gh
        try:
            with tempfile.TemporaryDirectory() as d, \
                    contextlib.redirect_stderr(io.StringIO()):
                sb.main(["--repos", "a", "--days", "0", "--dump-jobs",
                         f"{d}/jobs.jsonl", "--out-json", f"{d}/r.json"])
                with open(f"{d}/jobs.jsonl") as f:
                    records = [json.loads(line) for line in f]
                with open(f"{d}/r.json") as f:
                    org = json.load(f)["org"]
        finally:
            sb.gh = original_gh
        jobs = [r for r in records if "started_at" in r]
        self.assertEqual([(r.get("runner_id", "absent"), r.get("conclusion", "absent"))
                          for r in jobs],
                         [(7, "success"), (None, "cancelled"), (0, "skipped"),
                          ("absent", "absent")])
        self.assertEqual((org["jobs"], org["excluded_no_runner"]), (2, 2))

    def test_status_annotation_shows_excluded_count_or_na(self):
        report = sb.aggregate([j(0, 10, runner_id=7), j(0, 10, runner_id=None)])
        notices = sb.render_annotations(report)
        self.assertLessEqual(len(notices), 8)
        self.assertIn("title=slot-budget status", notices[-1])
        self.assertIn("jobs excluded (no runner assigned): 1", notices[-1])
        del report["org"]["excluded_no_runner"]
        self.assertIn("jobs excluded (no runner assigned): n/a",
                      sb.render_annotations(report)[-1])
        self.assertIn("jobs excluded (no runner assigned): n/a", sb.render(report))


class Aggregate(unittest.TestCase):
    def test_jobs_per_run(self):
        jobs = [j(0, 10, run=1), j(0, 10, run=1), j(0, 10, run=1),
                j(0, 5, run=2), {"repo": "a", "workflow": "ci", "run_id": 3},
                j(0, 10, repo="b", wf="x", run=4)]
        a = sb.aggregate(jobs)
        self.assertEqual(a["repos"]["a"]["runs"], 3)
        self.assertEqual(a["repos"]["a"]["jobs"], 4)
        self.assertEqual(a["repos"]["a"]["jobs_per_run_median"], 1)
        self.assertEqual(a["repos"]["a"]["jobs_per_run_p90"], 3)
        self.assertEqual(a["repos"]["a"]["hosted_min"], 35.0)
        self.assertEqual(a["workflows"]["b/x"]["jobs"], 1)
        self.assertEqual(a["org"]["runs"], 4)

    def test_headroom(self):
        self.assertEqual(sb.headroom(136, 180), (44, 44 / 180 * 100))
        a = sb.aggregate([j(0, 10), j(0, 10)], cap=10)
        self.assertEqual(a["org"]["headroom"], 8)
        self.assertEqual(a["org"]["headroom_pct"], 80.0)
        self.assertEqual(sb.headroom(190, 180)[0], -10)

    def test_setup_timing_is_recorded_per_job(self):
        job = j(0, 10, steps=[
            {"name": "Set up job", "started_at": "2026-12-10T10:00:00Z"},
            {"name": "Checkout", "started_at": "2026-12-10T10:02:00Z"},
            {"name": "Complete job", "started_at": "2026-12-10T10:10:00Z"},
        ])
        timing = sb.job_timing(job)
        self.assertEqual(timing["first_real_step"], "Checkout")
        self.assertEqual(timing["time_to_first_step_min"], 2.0)
        self.assertEqual(timing["duration_min"], 10.0)
        self.assertEqual(timing["setup_fraction"], 0.2)
        report = sb.aggregate([{**job, **timing}])
        self.assertEqual(report["setup_timing"]["a/ci"]["setup_fraction_p50"], 0.2)
        self.assertIn("setup fraction p50", sb.render(report))

    def test_setup_timing_excludes_self_hosted_jobs(self):
        hosted = j(0, 10, steps=[
            {"name": "Checkout", "started_at": "2026-12-10T10:02:00Z"},
        ])
        self_hosted = j(0, 20, run=2, labels=["self-hosted"], steps=[
            {"name": "Checkout", "started_at": "2026-12-10T10:10:00Z"},
        ])
        setup = sb.aggregate([
            {**hosted, **sb.job_timing(hosted)},
            {**self_hosted, **sb.job_timing(self_hosted)},
        ])["setup_timing"]["a/ci"]
        self.assertEqual(setup["jobs"], 1)
        self.assertEqual(setup["job_duration_p50_min"], 10.0)
        self.assertEqual(setup["setup_fraction_p50"], 0.2)


class Cli(unittest.TestCase):
    def test_invalid_budget_minutes_are_rejected(self):
        with tempfile.NamedTemporaryFile("w") as f:
            for value in ("-1", "nan", "inf", "-inf"):
                with self.subTest(value=value), \
                        contextlib.redirect_stderr(io.StringIO()), \
                        self.assertRaises(SystemExit) as exc:
                    sb.main(["--jobs-file", f.name, "--budget-minutes", value])
                self.assertEqual(exc.exception.code, 2)

    def test_offline_json(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write("\n".join(json.dumps(x) for x in [j(0, 10), j(5, 15)]) + "\n")
            f.flush()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = sb.main(["--jobs-file", f.name, "--json", "--cap", "180"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["org"]["peak"], 2)

    def test_markdown(self):
        self.assertIn("| a | 1 | 1 |", sb.render(sb.aggregate([j(0, 10)])))


class Outputs(unittest.TestCase):
    """One invocation writes md, json and jsonl from a single fetch."""

    def fake_live(self, calls):
        def live(org, repo, days, errors, max_runs=0, progress=None,
                 budget_start=None, budget_minutes=0, workers=4):
            calls.append(repo)
            if max_runs:
                errors.append(f"{repo}: truncated to {max_runs} runs (partial)")
            yield {"repo": repo, "workflow": "ci", "run_id": 1}
            yield {**j(0, 10, repo=repo), "labels": ["ubuntu-latest"]}
            yield {**j(5, 15, repo=repo), "labels": ["ubuntu-latest"]}
        return live

    def run_live(self, d, extra=()):
        calls = []
        orig = sb.live_jobs
        sb.live_jobs = self.fake_live(calls)
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                rc = sb.main(["--repos", "a,b", "--out-md", f"{d}/r.md",
                              "--out-json", f"{d}/r.json",
                              "--dump-jobs", f"{d}/jobs.jsonl", *extra])
        finally:
            sb.live_jobs = orig
        return rc, calls

    def test_single_fetch_three_outputs_and_offline_equal(self):
        with tempfile.TemporaryDirectory() as d:
            rc, calls = self.run_live(d)
            self.assertEqual(rc, 0)
            self.assertEqual(calls, ["a", "b"])
            self.assertEqual(json.loads(open(f"{d}/r.json").read())["org"]["peak"], 4)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                sb.main(["--jobs-file", f"{d}/jobs.jsonl"])
            self.assertEqual(buf.getvalue().strip(), open(f"{d}/r.md").read().strip())

    def test_truncation_reported_partial(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _ = self.run_live(d, ["--max-runs-per-repo", "1"])
            self.assertEqual(rc, 2)
            self.assertIn("partial", open(f"{d}/r.md").read().lower())
            self.assertTrue(json.loads(open(f"{d}/r.json").read())["errors"])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                rc2 = sb.main(["--jobs-file", f"{d}/jobs.jsonl"])
            self.assertEqual(rc2, 2)
            self.assertEqual(buf.getvalue().strip(), open(f"{d}/r.md").read().strip())


class RunListCap(unittest.TestCase):
    """GitHub returns at most 1,000 runs per query, then an empty page."""

    def fetch(self, busy_hours, extra=(), fail_hour=None):
        """Run main() against a stub API where each busy hour ("HH") has the
        given number of runs. Returns (rc, report, status notice, queries)."""
        runs = [{"id": f"{h}-{n}", "name": "CI"}  # newest first, like the API
                for h in sorted(busy_hours, reverse=True)
                for n in range(busy_hours[h])]
        queries = []

        def fake_gh(path, budget_start=None, budget_minutes=0):
            if "/actions/runs?" not in path:
                return {"jobs": [{"started_at": "2026-12-10T10:00:00Z",
                                  "completed_at": "2026-12-10T10:10:00Z"}]}
            created = path.split("created=")[1].split("&")[0]
            page = int(path.rsplit("page=", 1)[1])
            if page == 1:
                queries.append(created)
            found = runs
            if ".." in created:
                hour = created.split("T")[1][:2]
                if hour == fail_hour:
                    raise sb.FetchError("HTTP 502")
                found = [r for r in runs if r["id"].startswith(hour)]
            return {"total_count": len(found),
                    "workflow_runs": found[:1000][(page - 1) * 100:page * 100]}

        original_gh, sb.gh = sb.gh, fake_gh
        try:
            with tempfile.TemporaryDirectory() as d, \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = sb.main(["--repos", "a", "--days", "0",
                              "--out-json", f"{d}/r.json", *extra])
                with open(f"{d}/r.json") as f:
                    report = json.load(f)
        finally:
            sb.gh = original_gh
        return rc, report, sb.render_annotations(report)[-1], queries

    def test_day_under_cap_is_queried_once(self):
        rc, report, status, queries = self.fetch({"03": 999})
        self.assertEqual((rc, len(queries)), (0, 1))
        self.assertEqual(report["repos"]["a"]["runs"], 999)
        self.assertIn("partial: no; truncated: no;", status)

    def test_capped_day_is_split_into_hours_without_loss_or_duplicates(self):
        rc, report, status, queries = self.fetch({"03": 500, "14": 536})
        self.assertEqual(len(queries), 25)
        day = queries[0]
        self.assertEqual(set(queries[1:]), {
            f"{day}T{h:02d}:00:00Z..{day}T{h:02d}:59:59Z" for h in range(24)})
        self.assertEqual(report["repos"]["a"]["runs"], 1036)
        self.assertEqual((rc, report["errors"]), (0, []))
        self.assertIn("partial: no; truncated: no;", status)

    def test_hour_still_at_cap_is_partial_and_truncated(self):
        rc, report, status, queries = self.fetch({"03": 1036, "14": 5})
        self.assertEqual(rc, 2)
        self.assertEqual(report["errors"], [
            f"a: {queries[0]}T03 truncated at the 1000-run API cap (partial)"])
        self.assertIn("partial: yes; truncated: yes; "
                      "read errors (incl. truncation): 1", status)

    def test_failed_hour_is_partial_and_other_hours_are_kept(self):
        rc, report, status, _ = self.fetch({"03": 500, "14": 536}, fail_hour="14")
        self.assertEqual(rc, 2)
        self.assertEqual(report["repos"]["a"]["runs"], 1036)
        self.assertIn("partial: yes;", status)

    def test_no_split_when_max_runs_is_already_reached(self):
        rc, report, status, queries = self.fetch(
            {"03": 500, "14": 536}, ["--max-runs-per-repo", "3"])
        self.assertEqual((rc, len(queries)), (2, 1))
        self.assertEqual(report["repos"]["a"]["runs"], 3)
        self.assertEqual(report["errors"],
                         ["a: truncated to 3 of 1000+ runs (partial)"])
        self.assertIn("partial: yes; truncated: yes;", status)


class Budget(unittest.TestCase):
    def test_deadline_expiring_during_jobs_request_writes_partial_reports(self):
        with tempfile.TemporaryDirectory() as d:
            gh_calls = []
            now = [10]
            original_gh, original_monotonic = sb.gh, sb.time.monotonic

            def fake_gh(path, budget_start=None, budget_minutes=0):
                gh_calls.append(path)
                if "/actions/runs?" in path:
                    return {"workflow_runs": [{"id": 77, "name": "CI"}]}
                now[0] = 70
                return {"jobs": [{
                    "started_at": "2026-12-10T10:00:00Z",
                    "completed_at": "2026-12-10T10:10:00Z",
                    "labels": ["ubuntu-latest"],
                    "runner_group_name": "GitHub Actions",
                    "steps": [],
                }]}

            sb.gh = fake_gh
            sb.time.monotonic = lambda: now[0]
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    rc = sb.main([
                        "--repos", "a", "--days", "0", "--budget-minutes", "1",
                        "--out-md", f"{d}/report.md", "--out-json", f"{d}/report.json",
                    ])
            finally:
                sb.gh, sb.time.monotonic = original_gh, original_monotonic

            expected = "time budget of 1 min spent; results partial"
            self.assertEqual(rc, 2)
            self.assertEqual(len(gh_calls), 2)
            report = json.loads(open(f"{d}/report.json").read())
            self.assertEqual(report["partial_reason"], expected)
            self.assertIn(expected, open(f"{d}/report.md").read())

    def test_spent_budget_stops_fetching_and_writes_partial_reports(self):
        with tempfile.TemporaryDirectory() as d:
            gh_calls = []
            original_gh, original_monotonic = sb.gh, sb.time.monotonic
            now = [10]

            def fake_gh(path, budget_start=None, budget_minutes=0):
                gh_calls.append(path)
                now[0] = 70
                return {"workflow_runs": [{"id": 77, "name": "CI"}]}

            sb.gh = fake_gh
            sb.time.monotonic = lambda: now[0]
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    rc = sb.main([
                        "--repos", "a,b", "--days", "0", "--budget-minutes", "1",
                        "--out-md", f"{d}/report.md", "--out-json", f"{d}/report.json",
                        "--dump-jobs", f"{d}/jobs.jsonl",
                    ])
            finally:
                sb.gh, sb.time.monotonic = original_gh, original_monotonic

            self.assertEqual(rc, 2)
            self.assertEqual(len(gh_calls), 1)
            self.assertNotIn("/jobs?", gh_calls[0])
            report = json.loads(open(f"{d}/report.json").read())
            expected = "time budget of 1 min spent; results partial"
            self.assertEqual(report["partial_reason"], expected)
            self.assertIn(expected, open(f"{d}/report.md").read())
            replay = json.loads(open(f"{d}/jobs.jsonl").read())
            self.assertEqual(replay["error"], expected)
            with contextlib.redirect_stdout(io.StringIO()):
                rc = sb.main(["--jobs-file", f"{d}/jobs.jsonl",
                              "--out-json", f"{d}/replay.json",
                              "--out-md", f"{d}/replay.md"])
            self.assertEqual(rc, 2)
            self.assertEqual(json.loads(open(f"{d}/replay.json").read())["partial_reason"],
                             expected)
            self.assertIn(expected, open(f"{d}/replay.md").read())

    def test_zero_budget_is_unlimited(self):
        with tempfile.TemporaryDirectory() as d:
            gh_calls = []
            original_gh, original_monotonic = sb.gh, sb.time.monotonic

            def fake_gh(path, budget_start=None, budget_minutes=0):
                gh_calls.append(path)
                if "/actions/runs?" in path:
                    return {"workflow_runs": [{"id": 77, "name": "CI"}]}
                return {"jobs": [{
                    "started_at": "2026-12-10T10:00:00Z",
                    "completed_at": "2026-12-10T10:10:00Z",
                    "labels": ["ubuntu-latest"],
                    "runner_group_name": "GitHub Actions",
                    "steps": [],
                }]}

            sb.gh = fake_gh
            sb.time.monotonic = lambda: 100
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    rc = sb.main([
                        "--repos", "a", "--days", "0", "--budget-minutes", "0",
                        "--out-json", f"{d}/report.json",
                    ])
            finally:
                sb.gh, sb.time.monotonic = original_gh, original_monotonic

            self.assertEqual(rc, 0)
            self.assertEqual(len(gh_calls), 2)
            report = json.loads(open(f"{d}/report.json").read())
            self.assertIsNone(report["partial_reason"])
            self.assertEqual(report["repos"]["a"]["jobs"], 1)


class Workers(unittest.TestCase):
    """Per-run jobs pages are fetched by at most --workers threads."""

    WAIT = 10  # seconds before a test that would deadlock fails instead

    def run_main(self, runs, on_jobs, extra=()):
        """Run main() on a stub API with run ids 1..runs; on_jobs(run_id) is
        called in the worker thread. Returns (rc, report, dumped records)."""
        def fake_gh(path, budget_start=None, budget_minutes=0):
            if "/actions/runs?" in path:
                return {"workflow_runs": [{"id": n, "name": "CI"}
                                          for n in range(1, runs + 1)]}
            run_id = int(path.split("/actions/runs/")[1].split("/")[0])
            on_jobs(run_id)
            return {"jobs": [{"started_at": "2026-12-10T10:00:00Z",
                              "completed_at": f"2026-12-10T10:{run_id:02d}:00Z",
                              "runner_id": run_id}]}

        original_gh, sb.gh = sb.gh, fake_gh
        try:
            with tempfile.TemporaryDirectory() as d, \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = sb.main(["--repos", "a", "--days", "0",
                              "--out-json", f"{d}/r.json",
                              "--dump-jobs", f"{d}/jobs.jsonl", *extra])
                with open(f"{d}/r.json") as f:
                    report = json.load(f)
                with open(f"{d}/jobs.jsonl") as f:
                    records = [json.loads(line) for line in f]
        finally:
            sb.gh = original_gh
        return rc, report, records

    def test_output_is_the_same_for_any_worker_count(self):
        serial = self.run_main(12, lambda run_id: None, ["--workers", "1"])
        finished, second_done = [], threading.Event()

        def out_of_order(run_id):
            if run_id == 1:
                self.assertTrue(second_done.wait(self.WAIT))
            finished.append(run_id)
            if run_id == 2:
                second_done.set()

        parallel = self.run_main(12, out_of_order, ["--workers", "4"])
        self.assertLess(finished.index(2), finished.index(1))
        self.assertEqual(parallel, serial)
        self.assertEqual(serial[0], 0)
        self.assertEqual([r["run_id"] for r in serial[2] if "started_at" in r],
                         list(range(1, 13)))

    def test_requests_in_flight_reach_but_never_exceed_workers(self):
        for workers in (2, 4):
            with self.subTest(workers=workers):
                # Each request returns only once `workers` of them are in flight.
                barrier = threading.Barrier(workers)
                lock, active, most = threading.Lock(), [0], [0]

                def on_jobs(run_id):
                    with lock:
                        active[0] += 1
                        most[0] = max(most[0], active[0])
                    try:
                        barrier.wait(self.WAIT)
                    finally:
                        with lock:
                            active[0] -= 1

                rc, _, _ = self.run_main(12, on_jobs, ["--workers", str(workers)])
                self.assertEqual((rc, most[0]), (0, workers))

    def test_failed_run_is_partial_and_other_runs_are_kept(self):
        def on_jobs(run_id):
            if run_id == 3:
                raise sb.FetchError("run 3: HTTP 404")

        rc, report, records = self.run_main(8, on_jobs, ["--workers", "4"])
        self.assertEqual((rc, report["errors"]), (2, ["run 3: HTTP 404"]))
        self.assertEqual([r["run_id"] for r in records if "started_at" in r],
                         [1, 2, 4, 5, 6, 7, 8])
        self.assertIn("partial: yes;", sb.render_annotations(report)[-1])

    def test_spent_budget_keeps_fetched_runs_and_is_reported_once(self):
        now, requested = [10], []
        fetched = {n: threading.Event() for n in range(1, 21)}
        expired = threading.Event()
        original_paged, original_monotonic = sb.paged, sb.time.monotonic

        def paged(path, *args):
            result = original_paged(path, *args)
            if path.endswith("/jobs"):
                fetched[int(path.split("/")[-2])].set()
            return result

        def on_jobs(run_id):
            requested.append(run_id)
            if run_id == 3:  # spends the budget once 1, 2 and 4 are fetched
                for n in (1, 2, 4):
                    self.assertTrue(fetched[n].wait(self.WAIT))
                now[0] = 70
                expired.set()
            elif run_id > 4:
                self.assertTrue(expired.wait(self.WAIT))

        sb.paged, sb.time.monotonic = paged, lambda: now[0]
        try:
            rc, report, records = self.run_main(
                20, on_jobs, ["--workers", "4", "--budget-minutes", "1"])
        finally:
            sb.paged, sb.time.monotonic = original_paged, original_monotonic

        expected = "time budget of 1 min spent; results partial"
        self.assertEqual((rc, report["errors"]), (2, [expected]))
        self.assertEqual(report["partial_reason"], expected)
        self.assertEqual([r["run_id"] for r in records if "started_at" in r],
                         [1, 2, 4])
        self.assertEqual([r for r in records if "error" in r], [{"error": expected}])
        # 1, 2 and 4 freed three threads; nothing else may start after expiry.
        self.assertLessEqual(set(requested), set(range(1, 8)))

    def test_fewer_than_one_worker_is_rejected(self):
        for value in ("0", "-1", "1.5"):
            err = io.StringIO()
            with self.subTest(value=value), contextlib.redirect_stderr(err), \
                    self.assertRaises(SystemExit) as exc:
                sb.main(["--repos", "", "--workers", value])
            self.assertEqual(exc.exception.code, 2)
            self.assertIn("must be an integer >= 1", err.getvalue())


class Retry(unittest.TestCase):
    def run_gh(self, results):
        class R:
            def __init__(s, rc, err, out=""):
                s.returncode, s.stderr, s.stdout = rc, err, out
        seq = [R(*x) for x in results]
        sleeps = []
        o_run, o_sleep = sb.subprocess.run, sb.time.sleep
        sb.subprocess.run = lambda *a, **k: seq.pop(0)
        sb.time.sleep = sleeps.append
        try:
            return sb.gh("x"), sleeps
        finally:
            sb.subprocess.run, sb.time.sleep = o_run, o_sleep

    def test_rate_limit_retried_with_long_backoff(self):
        out, sleeps = self.run_gh([(1, "gh: API rate limit exceeded (HTTP 403)"),
                                   (0, "", "{}")])
        self.assertEqual(out, {})
        self.assertTrue(sleeps and sleeps[0] >= 10 and max(sb.RATE_DELAYS) <= 60)

    def test_other_failure_not_retried(self):
        with self.assertRaises(sb.FetchError):
            self.run_gh([(1, "HTTP 404 Not Found")])

    STREAM_ERROR = "stream error: stream ID 1; CANCEL; received from peer"

    def test_dropped_connection_retried(self):
        for err in (self.STREAM_ERROR, "read tcp: Connection reset by peer"):
            with self.subTest(err=err):
                out, sleeps = self.run_gh([(1, err), (0, "", "{}")])
                self.assertEqual((out, sleeps), ({}, [sb.RETRY_DELAYS[0]]))

    def test_dropped_connection_raises_once_retries_run_out(self):
        failures = [(1, self.STREAM_ERROR)] * len(sb.RETRY_DELAYS)
        success = (0, "", "{}")
        out, sleeps = self.run_gh([*failures, success])
        self.assertEqual((out, sleeps), ({}, list(sb.RETRY_DELAYS)))
        with self.assertRaisesRegex(sb.FetchError, "stream error"):
            self.run_gh([*failures, failures[0], success])

    def test_request_timeout_is_bounded_by_remaining_budget(self):
        calls = []
        original_run, original_monotonic = sb.subprocess.run, sb.time.monotonic

        def timeout_run(*args, **kwargs):
            calls.append(kwargs["timeout"])
            raise sb.subprocess.TimeoutExpired(args[0], kwargs["timeout"])

        sb.subprocess.run = timeout_run
        sb.time.monotonic = lambda: 10
        try:
            with self.assertRaises(sb.BudgetExceeded):
                sb.gh("x", budget_start=10, budget_minutes=1)
        finally:
            sb.subprocess.run, sb.time.monotonic = original_run, original_monotonic

        self.assertEqual(calls, [60])


if __name__ == "__main__":
    unittest.main()
