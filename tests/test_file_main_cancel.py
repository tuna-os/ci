import contextlib, importlib.util, io, json, pathlib, unittest
from unittest import mock

_root = pathlib.Path(__file__).resolve().parent.parent


def _load():
    _s = importlib.util.spec_from_file_location(
        "file_main_cancel", _root / "scripts" / "file-main-cancel.py")
    mod = importlib.util.module_from_spec(_s)
    _s.loader.exec_module(mod)
    return mod


DOC = (_root / "docs" / "main-cancel-superseded.md").read_text()
COMMON_LINE = "No gate dropped: same jobs run on PRs and on the latest main commit."


class Parse(unittest.TestCase):
    def setUp(self):
        self.fm = _load()
        self.issues = self.fm.build_issues(DOC)

    def test_four_targets(self):
        self.assertEqual([i["repo"] for i in self.issues],
                         ["spindle", "tuna-mail", "hive", "gtk-office-suite"])

    def test_titles(self):
        t = {i["repo"]: i["title"] for i in self.issues}
        self.assertEqual(t["spindle"],
                         "ci(concurrency): cancel superseded main runs of ci and compliance")
        self.assertEqual(t["tuna-mail"],
                         "ci(concurrency): cancel superseded main runs of build-android and quality")
        self.assertEqual(t["hive"],
                         "ci(docker): dedupe push-vs-PR runs and cancel superseded runs")
        self.assertEqual(t["gtk-office-suite"],
                         "ci(concurrency): cancel superseded main gui-tests; drop event_name from render-parity group")

    def test_bodies_self_contained(self):
        for i in self.issues:
            self.assertIn(COMMON_LINE, i["body"])
            self.assertIn("7-day before/after", i["body"])
            self.assertNotIn("common criteria above", i["body"])
            self.assertNotIn("the group above", i["body"])
            self.assertIn("see the acceptance criteria below", i["body"])
            self.assertTrue(i["body"].rstrip().endswith("Refs tuna-os/ci#28"))
            self.assertNotIn("(gtk)", i["repo"])

    def test_repos_filter(self):
        issues = self.fm.build_issues(DOC, repos=["spindle", "gtk-office-suite"])
        self.assertEqual([i["repo"] for i in issues], ["spindle", "gtk-office-suite"])
        with self.assertRaises(ValueError):
            self.fm.build_issues(DOC, repos=["unknown-repo"])


class Apply(unittest.TestCase):
    def setUp(self):
        self.fm = _load()
        self.issues = self.fm.build_issues(DOC)

    def test_skips_existing(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            out = "[]"
            if "tuna-os/spindle" in cmd and cmd[1:3] == ["issue", "list"]:
                out = json.dumps([{"title": next(i["title"] for i in self.issues if i["repo"] == "spindle")}])
            return mock.Mock(returncode=0, stdout=out, stderr="")

        with mock.patch.object(self.fm.subprocess, "run", side_effect=run):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(self.fm.apply(self.issues), 0)
        creates = [c for c in calls if c[1:3] == ["issue", "create"]]
        self.assertEqual(len(creates), 3)
        self.assertFalse(any("tuna-os/spindle" in c for c in creates))
        for c in calls:
            self.assertIsInstance(c, list)

    def test_partial_title_match_not_skipped(self):
        def run(cmd, **kw):
            out = json.dumps([{"title": "other: " + self.issues[0]["title"]}])
            return mock.Mock(returncode=0, stdout=out if cmd[1:3] == ["issue", "list"] else "url", stderr="")

        with mock.patch.object(self.fm.subprocess, "run", side_effect=run) as r:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(self.fm.apply(self.issues), 0)
        self.assertEqual(sum(c.args[0][1:3] == ["issue", "create"] for c in r.call_args_list), 4)

    def test_failures_exit_nonzero(self):
        def run(cmd, **kw):
            if cmd[1:3] == ["issue", "list"]:
                return mock.Mock(returncode=0, stdout="[]", stderr="")
            return mock.Mock(returncode=1, stdout="", stderr="boom")

        with mock.patch.object(self.fm.subprocess, "run", side_effect=run):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(self.fm.main(["--apply"]), 1)
            self.assertIn("create failed: boom", err.getvalue())

    def test_dry_run_no_subprocess(self):
        with mock.patch.object(self.fm.subprocess, "run") as r:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(self.fm.main([]), 0)
            r.assert_not_called()
            self.assertIn("=== tuna-os/gtk-office-suite", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
