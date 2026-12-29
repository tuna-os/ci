import importlib.util
import json
import pathlib
import subprocess
import tempfile
import unittest

_P = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "installer-627-641-measure.py"


def _load():
    spec = importlib.util.spec_from_file_location("installer_627_641_measure", _P)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FirstNonSkippedTests(unittest.TestCase):
    def test_skipped_paths_return_none(self):
        m = _load()
        paths = [
            "README.md",
            "docs/RELEASE.md",
            "frontends/kde/src/main.cpp",
            ".tekton/e2e.yaml",
        ]
        self.assertIsNone(m.first_non_skipped(paths))

    def test_returns_first_non_skipped_path(self):
        m = _load()
        paths = [
            "frontends/cosmic/src/ui.rs",
            "docs/RELEASE.md",
            ".github/workflows/screenshots-cosmic.yml",
            "tests/unit/test_cosmic_atspi_dump.py",
        ]
        self.assertEqual(
            m.first_non_skipped(paths),
            ".github/workflows/screenshots-cosmic.yml",
        )


class SummarizeRunJobsTests(unittest.TestCase):
    def test_computes_job_waits_and_run_wall(self):
        m = _load()
        run = {
            "id": 101,
            "created_at": "2026-12-22T11:21:24Z",
            "conclusion": "success",
        }
        jobs = [
            {
                "name": "E2E gate",
                "conclusion": "success",
                "created_at": "2026-12-22T11:21:25Z",
                "started_at": "2026-12-22T11:48:07Z",
                "completed_at": "2026-12-22T11:48:13Z",
                "labels": ["ubuntu-24.04"],
            },
            {
                "name": "E2E (install gnome)",
                "conclusion": "success",
                "created_at": "2026-12-22T12:37:22Z",
                "started_at": "2026-12-22T13:13:47Z",
                "completed_at": "2026-12-22T13:16:11Z",
                "labels": ["ubuntu-24.04"],
            },
            {
                "name": "Skipped job",
                "conclusion": "skipped",
                "created_at": "2026-12-22T11:48:13Z",
                "started_at": "2026-12-22T11:48:13Z",
                "completed_at": "2026-12-22T11:48:13Z",
                "labels": [],
            },
        ]
        rec, ran_jobs = m.summarize_run_jobs(run, jobs)
        self.assertEqual(rec["jobs_ran"], 2)
        self.assertEqual(rec["jobs_skipped"], 1)
        self.assertEqual(rec["initial_queue_wait_min"], 26.7)
        self.assertEqual(rec["wall_created_to_end_min"], 114.8)
        self.assertEqual(rec["wall_first_start_to_end_min"], 88.1)
        self.assertEqual(len(ran_jobs), 2)
        self.assertEqual(ran_jobs[1]["wait_min"], 36.4)
        self.assertEqual(ran_jobs[1]["exec_min"], 2.4)


class CollectLiveSchemaTests(unittest.TestCase):
    def _build_fixture(self, tmp):
        repo_dir = pathlib.Path(tmp) / "installer"
        repo_dir.mkdir()

        def git(*args):
            return subprocess.check_output(
                ["git", "-C", str(repo_dir), *args], text=True
            ).strip()

        git("init", "-b", "dev")
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "Test")
        git("config", "uploadpack.allowAnySHA1InWant", "true")
        git("config", "uploadpack.allowFilter", "true")

        # Base commit before #641 cutover
        (repo_dir / "README.md").write_text("base\n", encoding="utf-8")
        git("add", "README.md")
        git("commit", "-m", "base")
        base_sha = git("rev-parse", "HEAD")

        # PR #642 branch off base_sha touching only frontends/kde/
        git("checkout", "-b", "pr-642", base_sha)
        (repo_dir / "frontends" / "kde").mkdir(parents=True)
        (repo_dir / "frontends" / "kde" / "ui.qml").write_text("qml\n", encoding="utf-8")
        git("add", "frontends/kde/ui.qml")
        git("commit", "-m", "fix(kde): ui")
        pr642_head = git("rev-parse", "HEAD")

        # #641 cutover on dev touching .github/workflows/flatpak.yml
        git("checkout", "dev")
        (repo_dir / ".github" / "workflows").mkdir(parents=True)
        (repo_dir / ".github" / "workflows" / "flatpak.yml").write_text("gate\n", encoding="utf-8")
        git("add", ".github/workflows/flatpak.yml")
        git("commit", "-m", "ci: add Flatpak gate (#641)")
        cutover_641 = git("rev-parse", "HEAD")

        # PR #643 branch off dev touching only frontends/kde/
        git("checkout", "-b", "pr-643", cutover_641)
        (repo_dir / "frontends" / "kde").mkdir(parents=True, exist_ok=True)
        (repo_dir / "frontends" / "kde" / "README.md").write_text("doc\n", encoding="utf-8")
        git("add", "frontends/kde/README.md")
        git("commit", "-m", "docs(kde): readme")
        pr643_head = git("rev-parse", "HEAD")

        # PR #650 branch off dev touching workflow
        git("checkout", "-b", "pr-650", cutover_641)
        (repo_dir / ".github" / "workflows" / "e2e.yml").write_text("e2e\n", encoding="utf-8")
        git("add", ".github/workflows/e2e.yml")
        git("commit", "-m", "ci: e2e")
        pr650_head = git("rev-parse", "HEAD")
        git("checkout", "dev")

        e2e_runs = [
            {
                "id": 1001, "event": "pull_request", "conclusion": "success",
                "created_at": "2026-12-21T16:22:34Z", "updated_at": "2026-12-21T16:30:34Z",
                "run_attempt": 1, "head_sha": pr642_head, "pull_requests": [{"number": 642}],
                "display_title": "fix(kde): ui",
            },
            {
                "id": 1002, "event": "pull_request", "conclusion": "success",
                "created_at": "2026-12-22T01:00:00Z", "updated_at": "2026-12-22T01:20:00Z",
                "run_attempt": 1, "head_sha": pr643_head, "pull_requests": [{"number": 643}],
                "display_title": "docs(kde): readme",
            },
        ]
        fp_runs = [
            {
                "id": 2001, "event": "pull_request", "conclusion": "success",
                "created_at": "2026-12-21T16:22:34Z", "updated_at": "2026-12-21T16:25:34Z",
                "run_attempt": 1, "head_sha": pr642_head, "pull_requests": [{"number": 642}],
                "display_title": "fix(kde): ui",
            },
            {
                "id": 2002, "event": "pull_request", "conclusion": "success",
                "created_at": "2026-12-21T23:25:48Z", "updated_at": "2026-12-21T23:44:00Z",
                "run_attempt": 1, "head_sha": pr642_head, "pull_requests": [],
                "display_title": "fix(kde): ui",
            },
            {
                "id": 2003, "event": "pull_request", "conclusion": "success",
                "created_at": "2026-12-22T00:08:03Z", "updated_at": "2026-12-22T00:08:15Z",
                "run_attempt": 1, "head_sha": pr643_head, "pull_requests": [{"number": 643}],
                "display_title": "docs(kde): readme",
            },
            {
                "id": 2004, "event": "pull_request", "conclusion": "success",
                "created_at": "2026-12-22T03:23:23Z", "updated_at": "2026-12-22T03:33:23Z",
                "run_attempt": 1, "head_sha": pr650_head, "pull_requests": [{"number": 650}],
                "display_title": "ci: e2e",
            },
            {
                "id": 2005, "event": "push", "head_branch": "dev", "conclusion": "success",
                "created_at": "2026-12-22T04:00:00Z", "updated_at": "2026-12-22T04:05:00Z",
                "run_attempt": 1, "head_sha": cutover_641, "pull_requests": [],
                "display_title": "ci: add Flatpak gate (#641)",
            },
        ]

        def mk_job(name, conc, c, s, e, label="ubuntu-24.04"):
            return {
                "name": name, "conclusion": conc, "labels": [label],
                "created_at": c, "started_at": s, "completed_at": e,
            }

        jobs_by_id = {
            1001: [mk_job("E2E (gnome)", "success", "2026-12-21T16:22:35Z", "2026-12-21T16:22:40Z", "2026-12-21T16:28:40Z")],
            1002: [
                mk_job("E2E gate", "success", "2026-12-22T01:00:01Z", "2026-12-22T01:05:01Z", "2026-12-22T01:05:07Z"),
                mk_job("E2E (gnome)", "success", "2026-12-22T01:05:08Z", "2026-12-22T01:10:08Z", "2026-12-22T01:16:08Z"),
            ],
            2001: [mk_job("Build (production)", "success", "2026-12-21T16:22:35Z", "2026-12-21T16:22:40Z", "2026-12-21T16:25:10Z")],
            2002: [
                mk_job("Flatpak gate", "success", "2026-12-21T23:25:49Z", "2026-12-21T23:32:13Z", "2026-12-21T23:32:22Z"),
                mk_job("Build (production)", "success", "2026-12-21T23:32:23Z", "2026-12-21T23:35:00Z", "2026-12-21T23:38:00Z"),
            ],
            2003: [
                mk_job("Flatpak gate", "success", "2026-12-22T00:08:04Z", "2026-12-22T00:08:10Z", "2026-12-22T00:08:16Z"),
                mk_job("Build (production)", "skipped", "2026-12-22T00:08:16Z", "2026-12-22T00:08:16Z", "2026-12-22T00:08:16Z"),
            ],
            2004: [
                mk_job("Flatpak gate", "success", "2026-12-22T03:23:24Z", "2026-12-22T03:24:00Z", "2026-12-22T03:24:10Z"),
                mk_job("Build (production)", "success", "2026-12-22T03:24:11Z", "2026-12-22T03:26:00Z", "2026-12-22T03:29:00Z"),
            ],
            2005: [
                mk_job("Flatpak gate", "success", "2026-12-22T04:00:01Z", "2026-12-22T04:00:10Z", "2026-12-22T04:00:20Z"),
                mk_job("Build (production)", "success", "2026-12-22T04:00:21Z", "2026-12-22T04:01:00Z", "2026-12-22T04:04:00Z"),
            ],
        }

        def fake_api(url):
            if "/workflows/e2e.yml/runs" in url:
                return {"total_count": len(e2e_runs), "workflow_runs": e2e_runs if "page=1" in url else []}
            if "/workflows/flatpak.yml/runs" in url:
                return {"total_count": len(fp_runs), "workflow_runs": fp_runs if "page=1" in url else []}
            if "/actions/runs/" in url and "/jobs" in url:
                rid = int(url.split("/actions/runs/")[1].split("/")[0])
                return {"jobs": jobs_by_id[rid]}
            if "/pulls?state=all" in url:
                return [{"number": 642, "created_at": "2026-12-21T22:40:26Z", "base": {"sha": base_sha}, "head": {"sha": pr642_head}}] if "page=1" in url else []
            if url.endswith("/pulls/642"):
                return {"number": 642, "created_at": "2026-12-21T22:40:26Z", "base": {"sha": base_sha}, "head": {"sha": pr642_head}}
            if f"/compare/{base_sha}...{cutover_641}" in url:
                return {"files": [{"filename": ".github/workflows/flatpak.yml"}]}
            raise AssertionError(f"Unexpected API URL: {url}")

        return {
            "repo_dir": repo_dir,
            "base_sha": base_sha,
            "cutover_641": cutover_641,
            "pr642_head": pr642_head,
            "pr643_head": pr643_head,
            "pr650_head": pr650_head,
            "fake_api": fake_api,
        }

    def test_no_html_scraper_remains(self):
        m = _load()
        self.assertFalse(hasattr(m, "parse_run_html_jobs"))

    def test_collect_live_produces_full_schema_and_passes_verify(self):
        m = _load()
        with tempfile.TemporaryDirectory() as tmp:
            fx = self._build_fixture(tmp)
            summary = m.collect_live(
                "tuna-os/installer",
                git_dir=str(fx["repo_dir"]),
                resample=True,
                detail_run_ids={1002, 2002},
                cutover_641_commit=fx["cutover_641"],
                api_get=fx["fake_api"],
            )

            self.assertIn("e2e_yml", summary)
            self.assertIn("flatpak_yml", summary)
            self.assertIn("combined_per_pr", summary)
            self.assertIn("field_sources", summary["queries"])
            self.assertIn("before_627_list_2026_12_21_1604_to_2200Z", summary["e2e_yml"])
            self.assertIn("after_627_list_2026_12_21_2201_to_2026_12_28_2340Z", summary["e2e_yml"])
            self.assertIn("jobs", summary["e2e_yml"]["after_627_stratified_sample_18"]["runs"][0])
            gate_runs = summary["flatpak_yml"]["after_641_gating_check_33_prs"]["runs"]
            self.assertEqual(len(gate_runs), 3)
            r642 = next(r for r in gate_runs if r["pr"] == 642)
            self.assertIn("gate_investigation", r642)
            self.assertEqual(r642["gate_investigation"]["pr_base_sha"], fx["base_sha"])
            self.assertEqual(r642["gate_investigation"]["compare_base_to_641_non_skipped"], [".github/workflows/flatpak.yml"])
            self.assertEqual(m.verify_summary(summary), [])

    def test_collect_live_fetches_missing_pr_commits_in_bare_single_branch_clone(self):
        m = _load()
        with tempfile.TemporaryDirectory() as tmp:
            fx = self._build_fixture(tmp)
            bare_dir = pathlib.Path(tmp) / "bare.git"
            subprocess.run(
                [
                    "git", "clone", "--bare", "--single-branch", "--branch", "dev",
                    f"file://{fx['repo_dir']}", str(bare_dir),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for sha in (fx["pr642_head"], fx["pr643_head"], fx["pr650_head"]):
                probe = subprocess.run(
                    ["git", "-C", str(bare_dir), "cat-file", "-e", f"{sha}^{{commit}}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self.assertNotEqual(probe.returncode, 0)

            summary = m.collect_live(
                "tuna-os/installer",
                git_dir=str(bare_dir),
                resample=True,
                detail_run_ids={1002, 2002},
                cutover_641_commit=fx["cutover_641"],
                api_get=fx["fake_api"],
            )

            self.assertFalse((bare_dir / "shallow").exists())
            self.assertEqual(m.verify_summary(summary), [])
            gate_runs = {r["pr"]: r for r in summary["flatpak_yml"]["after_641_gating_check_33_prs"]["runs"]}
            self.assertEqual(gate_runs[642]["merge_base"], fx["base_sha"])
            self.assertFalse(gate_runs[642]["merge_base_has_gate"])
            self.assertEqual(gate_runs[642]["changed_files"], ["frontends/kde/ui.qml"])
            self.assertFalse(gate_runs[642]["gate_investigation"]["f0918a797_is_ancestor_of_head"])
            self.assertEqual(gate_runs[643]["merge_base"], fx["cutover_641"])
            self.assertTrue(gate_runs[643]["merge_base_has_gate"])
            self.assertEqual(gate_runs[650]["changed_files"], [".github/workflows/e2e.yml"])

            mb, files = m.git_changed_files(str(bare_dir), "dev", fx["pr642_head"])
            self.assertEqual(mb, fx["base_sha"])
            self.assertEqual(files, ["frontends/kde/ui.qml"])
            self.assertTrue(m.git_is_ancestor(str(bare_dir), fx["base_sha"], fx["pr642_head"]))
            self.assertFalse(m.git_is_ancestor(str(bare_dir), fx["cutover_641"], fx["pr642_head"]))
            _, mt_files = m.git_merge_tree_diff(str(bare_dir), fx["cutover_641"], fx["pr642_head"])
            self.assertEqual(mt_files, ["frontends/kde/ui.qml"])


class VerifySummaryTests(unittest.TestCase):
    def test_committed_summary_passes_verification(self):
        m = _load()
        summary_path = (
            pathlib.Path(__file__).resolve().parent.parent
            / "data"
            / "summaries"
            / "installer-627-641-2026-12-29.json"
        )
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        errors = m.verify_summary(summary)
        self.assertEqual(errors, [])

    def test_verify_summary_catches_missing_combined_and_compare_evidence(self):
        m = _load()
        summary_path = (
            pathlib.Path(__file__).resolve().parent.parent
            / "data"
            / "summaries"
            / "installer-627-641-2026-12-29.json"
        )
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        del summary["combined_per_pr"]
        del summary["queries"]["field_sources"]
        errors = m.verify_summary(summary)
        self.assertTrue(any("combined_per_pr" in e for e in errors))
        self.assertTrue(any("field_sources" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
