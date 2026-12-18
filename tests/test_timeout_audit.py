import importlib.util, pathlib, unittest

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "timeout-audit.py"
_s = importlib.util.spec_from_file_location("timeout_audit", _p)
ta = importlib.util.module_from_spec(_s)
_s.loader.exec_module(ta)

FIXTURE = """\
name: ci
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - run: echo hi
        timeout-minutes: 999
  nolimit:
    runs-on: ubuntu-latest
    steps:
      - run: make
  huge:
    runs-on: ubuntu-latest
    timeout-minutes: 300  # too big
    steps:
      - run: make
  caller:
    uses: tuna-os/bst-ci/.github/workflows/x.yml@main
    with:
      a: b
env:
  X: 1
"""


class TimeoutAudit(unittest.TestCase):
    def test_counts(self):
        r = ta.audit(FIXTURE)
        self.assertEqual((r["total"], r["explicit"], r["exempt"]), (3, 2, 1))

    def test_missing(self):
        self.assertEqual(ta.audit(FIXTURE)["missing"], ["nolimit"])

    def test_oversized_default_and_custom(self):
        self.assertEqual(ta.audit(FIXTURE)["oversized"], [("huge", 300)])
        self.assertEqual(len(ta.audit(FIXTURE, 20)["oversized"]), 2)

    def test_reusable_caller_exempt(self):
        r = ta.audit(FIXTURE)
        self.assertNotIn("caller", r["missing"])


class LintModeTest(unittest.TestCase):
    def test_check_local_dir_fails_on_findings(self):
        import contextlib, io, tempfile
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "ci.yml").write_text(FIXTURE)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = ta.main(["--dir", d, "--check"])
            self.assertEqual(rc, 1)
            self.assertIn("nolimit", buf.getvalue())
            self.assertIn("huge", buf.getvalue())

    def test_check_local_dir_passes_when_clean(self):
        import contextlib, io, tempfile
        ok = "jobs:\n  a:\n    runs-on: x\n    timeout-minutes: 10\n"
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "ci.yml").write_text(ok)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ta.main(["--dir", d, "--check"]), 0)

    def test_report_counts_empty_text_as_finding(self):
        block, found = ta.report("r", [("a.yml", "")], 60)
        self.assertGreaterEqual(found, 1)
        self.assertIn("fetch failed", block)

    def test_check_empty_dir_fails_closed(self):
        import contextlib, io, tempfile
        with tempfile.TemporaryDirectory() as d:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ta.main(["--dir", d, "--check"]), 1)
                self.assertEqual(ta.main(["--dir", d]), 0)


if __name__ == "__main__":
    unittest.main()
