import importlib.util
import json
import pathlib
import sys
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


class HtmlParserTests(unittest.TestCase):
    def test_parses_pr_sha_and_job_statuses(self):
        m = _load()
        html = """
        <title>fix: test · tuna-os/installer@7da1c72</title>
        <a href="/tuna-os/installer/pull/642">#642</a>
        <streaming-graph-job>
          <svg class="octicon-check-circle-fill"></svg>
          <span data-target="streaming-graph-job.name"> Flatpak gate </span>
        </streaming-graph-job>
        <streaming-graph-job>
          <svg class="octicon-skip"></svg>
          <span data-target="streaming-graph-job.name"> Build (production) </span>
        </streaming-graph-job>
        """
        parsed = m.parse_run_html_jobs(html)
        self.assertEqual(parsed["pr"], 642)
        self.assertEqual(parsed["short_sha"], "7da1c72")
        self.assertEqual(parsed["job_names"], ["Flatpak gate"])
        self.assertEqual(parsed["skipped_job_names"], ["Build (production)"])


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


if __name__ == "__main__":
    unittest.main()
