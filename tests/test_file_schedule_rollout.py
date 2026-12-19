import importlib.util, pathlib, unittest
from unittest import mock

_root = pathlib.Path(__file__).resolve().parent.parent
_s = importlib.util.spec_from_file_location(
    "file_rollout", _root / "scripts" / "file-schedule-rollout.py")
fr = importlib.util.module_from_spec(_s)
_s.loader.exec_module(fr)

DOC = (_root / "docs" / "schedule-rollout.md").read_text()
COMMON_LINE = "Push, pull_request and workflow_dispatch runs are never skipped."
R5_TITLE = "ci(schedule): gate, group and stagger scheduled workflows"


class Parse(unittest.TestCase):
    def setUp(self):
        self.issues = fr.build_issues(DOC)

    def test_four_targets(self):
        self.assertEqual([i["repo"] for i in self.issues],
                         ["tuna-desktop", "gtk-office-suite", "spindle", "hive"])

    def test_titles(self):
        t = {i["repo"]: i["title"] for i in self.issues}
        self.assertEqual(t["tuna-desktop"],
                         "ci(schedule): skip scheduled ci when HEAD SHA already passed")
        self.assertEqual(t["gtk-office-suite"],
                         "ci(schedule): gate and stagger the daily stack")
        self.assertEqual(t["spindle"], "ci(schedule): gate compliance and stagger crons")
        self.assertTrue(t["hive"].startswith("ci(schedule): replace run_id"))

    def test_bodies(self):
        for i in self.issues:
            self.assertIn(COMMON_LINE, i["body"])
            self.assertIn("7-day before/after", i["body"])
            self.assertNotIn("paste the common", i["body"])
            self.assertTrue(i["body"].rstrip().endswith("Refs tuna-os/ci#29"))
            self.assertNotIn("(gtk)", i["repo"])

    def test_extra_repos(self):
        issues = fr.build_issues(DOC, extra=["foo"])
        self.assertEqual(len(issues), 5)
        self.assertEqual(issues[-1]["repo"], "foo")
        self.assertEqual(issues[-1]["title"], R5_TITLE)
        self.assertIn(COMMON_LINE, issues[-1]["body"])
        self.assertIn("Refs tuna-os/ci#29", issues[-1]["body"])


class Apply(unittest.TestCase):
    def test_skips_existing(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            out = "1\n" if "tuna-os/spindle" in cmd and cmd[1:3] == ["issue", "list"] else "0\n"
            return mock.Mock(returncode=0, stdout=out)

        with mock.patch.object(fr.subprocess, "run", side_effect=run):
            fr.apply(fr.build_issues(DOC))
        creates = [c for c in calls if c[1:3] == ["issue", "create"]]
        self.assertEqual(len(creates), 3)
        self.assertFalse(any("tuna-os/spindle" in c for c in creates))
        for c in calls:
            self.assertIsInstance(c, list)

    def test_dry_run_no_subprocess(self):
        with mock.patch.object(fr.subprocess, "run") as r:
            self.assertEqual(fr.main([]), 0)
            r.assert_not_called()


if __name__ == "__main__":
    unittest.main()
