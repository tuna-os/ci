from unittest import mock
import contextlib, importlib.util, io, pathlib, tempfile, unittest

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "workflow-audit.py"
_s = importlib.util.spec_from_file_location("workflow_audit", _p)
wa = importlib.util.module_from_spec(_s)
_s.loader.exec_module(wa)


def wf(on="on:\n  pull_request:\n", conc="", steps="      - run: make\n"):
    return f"name: x\n{on}{conc}jobs:\n  b:\n    runs-on: ubuntu-latest\n    steps:\n{steps}"


PR_ONLY = ("concurrency:\n  group: ${{ github.workflow }}-${{ github.ref }}\n"
           "  cancel-in-progress: ${{ github.event_name == 'pull_request' }}\n")
YES = ("concurrency:\n  group: ${{ github.workflow }}-${{ github.ref }}\n"
       "  cancel-in-progress: true\n")


class MainCancel(unittest.TestCase):
    def test_pr_only(self):
        self.assertEqual(wa.classify_main_cancel(wf(conc=PR_ONLY))["main_cancel"], "pr-only")

    def test_yes(self):
        self.assertEqual(wa.classify_main_cancel(wf(conc=YES))["main_cancel"], "yes")

    def test_false_and_missing(self):
        no = YES.replace("true", "false")
        self.assertEqual(wa.classify_main_cancel(wf(conc=no))["main_cancel"], "no")
        self.assertEqual(wa.classify_main_cancel(wf())["main_cancel"], "no")

    def test_job_level_concurrency(self):
        t = wf().replace("    runs-on", "    concurrency:\n      group: g\n"
                         "      cancel-in-progress: true\n    runs-on")
        r = wa.classify_main_cancel(t)
        self.assertEqual((r["main_cancel"], r["groups"]), ("yes", ["g"]))

    def test_group_event_name(self):
        c = "concurrency:\n  group: ${{ github.workflow }}-${{ github.event_name }}\n"
        self.assertTrue(wa.classify_main_cancel(wf(conc=c))["group_has_event_name"])
        self.assertFalse(wa.classify_main_cancel(wf(conc=YES))["group_has_event_name"])

    def test_double_run_unrestricted(self):
        on = "on:\n  push:\n    branches: ['**']\n  pull_request:\n"
        self.assertTrue(wa.classify_main_cancel(wf(on=on))["double_run"])
        on_blank = "on:\n  push:\n    branches: ['**']\n\n  pull_request:\n"
        self.assertTrue(wa.classify_main_cancel(wf(on=on_blank))["double_run"])
        on_quoted = "'on': # triggers\n  push:\n    branches: ['**']\n  pull_request:\n"
        self.assertTrue(wa.classify_main_cancel(wf(on=on_quoted))["double_run"])
        on_multi = "on:\n  push:\n    branches:\n      - '**'\n  pull_request:\n"
        self.assertTrue(wa.classify_main_cancel(wf(on=on_multi))["double_run"])
        on_inline = "on:\n  push: { branches: ['**'] }\n  pull_request:\n"
        self.assertTrue(wa.classify_main_cancel(wf(on=on_inline))["double_run"])
        self.assertTrue(wa.classify_main_cancel(wf(on="on: [push, pull_request]\n"))["double_run"])

    def test_no_double_run_when_restricted(self):
        on = "on:\n  push:\n    branches: [main]\n  pull_request:\n"
        self.assertFalse(wa.classify_main_cancel(wf(on=on))["double_run"])
        on_multi = "on:\n  push:\n    branches:\n      - main\n      - '**'\n  pull_request:\n"
        self.assertFalse(wa.classify_main_cancel(wf(on=on_multi))["double_run"])
        on_tags = "on:\n  push: { tags: ['v*'] }\n  pull_request:\n"
        self.assertFalse(wa.classify_main_cancel(wf(on=on_tags))["double_run"])

    def test_comma_expressions_in_concurrency(self):
        c = ("concurrency:\n"
             "  group: ${{ format('{0}-{1}', github.workflow, github.ref) }}\n"
             "  cancel-in-progress: ${{ contains(fromJson('[\"pull_request\",\"merge_group\"]'), github.event_name) }}\n")
        r = wa.classify_main_cancel(wf(conc=c))
        self.assertEqual(r["groups"], ["${{ format('{0}-{1}', github.workflow, github.ref) }}"])
        self.assertEqual(r["main_cancel"], "pr-only")
        c_flow = ("concurrency: { group: ${{ format('{0}-{1}', github.workflow, github.ref) }}, "
                  "cancel-in-progress: true }\n")
        rf = wa.classify_main_cancel(wf(conc=c_flow))
        self.assertEqual(rf["groups"], ["${{ format('{0}-{1}', github.workflow, github.ref) }}"])
        self.assertEqual(rf["main_cancel"], "yes")

    def test_publishes_hint(self):
        s = "      - run: docker push ghcr.io/x/y\n"
        self.assertTrue(wa.classify_main_cancel(wf(steps=s))["publishes_hint"])
        self.assertFalse(wa.classify_main_cancel(wf())["publishes_hint"])

    def test_dir_mode(self):
        with tempfile.TemporaryDirectory() as d:
            w = pathlib.Path(d) / ".github" / "workflows"
            w.mkdir(parents=True)
            (w / "ci.yml").write_text(wf(conc=YES))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                wa.main(["--dir", d, "--main-cancel"])
            self.assertIn("ci.yml: main_cancel=yes", buf.getvalue())

    def test_max_parallel_and_merge_group(self):
        t = wf(on="on:\n  pull_request:\n  merge_group:\n").replace(
            "    runs-on", "    strategy:\n      max-parallel: 2\n    runs-on")
        r = wa.classify_main_cancel(t)
        self.assertEqual(r["max_parallel"], ["2"])
        self.assertTrue(r["merge_group"])
        r = wa.classify_main_cancel(wf())
        self.assertEqual(r["max_parallel"], [])
        self.assertFalse(r["merge_group"])

    def test_matrix_fields_and_path_filter(self):
        t = ("on:\n  pull_request:\n    paths: [src/**]\n"
             "jobs:\n  test:\n    strategy:\n      fail-fast: false\n"
             "      max-parallel: 2\n      matrix:\n"
             "        os: [ubuntu-latest, windows-latest]\n"
             "        python: ['3.11', '3.12']\n"
             "    runs-on: ${{ matrix.os }}\n")
        r = wa.classify_main_cancel(t)
        self.assertEqual(r["matrices"], [{
            "job": "test", "dimensions": {"os": 2, "python": 2},
            "size": 4, "size_basis": "cartesian", "include_rows": 0,
            "exclude_rows": 0, "max_parallel": "2", "fail_fast": False}])
        self.assertTrue(r["path_filterable"])
        row = wa.main_cancel_row("fixture.yml", t)
        self.assertIn("size=4(cartesian)", row)
        self.assertIn("max_parallel=2,fail_fast=False", row)
        self.assertIn("path_filterable=True", row)

    def test_block_matrix_lists_are_scoped_to_their_keys(self):
        t = ("jobs:\n  test:\n    strategy:\n      matrix:\n"
             "        os:\n          - ubuntu-latest\n          - windows-latest\n"
             "        python:\n          - '3.11'\n          - '3.12'\n"
             "        include:\n          - os: macos-latest\n            python: '3.12'\n"
             "        exclude:\n          - os: windows-latest\n            python: '3.11'\n"
             "    runs-on: ${{ matrix.os }}\n")
        matrix = wa.classify_main_cancel(t)["matrices"][0]
        self.assertEqual(matrix["dimensions"], {"os": 2, "python": 2})
        self.assertEqual(matrix["size"], 4)
        self.assertEqual(matrix["include_rows"], 1)
        self.assertEqual(matrix["exclude_rows"], 1)

    def test_inline_include_mapping_counts_as_one_row(self):
        t = ("jobs:\n  test:\n    strategy:\n      matrix:\n"
             "        include: [{os: ubuntu-latest, python: '3.12'}]\n")
        matrix = wa.classify_main_cancel(t)["matrices"][0]
        self.assertEqual(matrix["size"], 1)
        self.assertEqual(matrix["include_rows"], 1)

    def test_dir_mode_serialization_fields(self):
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "a.yml").write_text(
                wf(on="on:\n  merge_group:\n").replace(
                    "    runs-on", "    strategy:\n      max-parallel: 3\n    runs-on"))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                wa.main(["--dir", d])
            self.assertIn("max_parallel=['3']", buf.getvalue())
            self.assertIn("merge_group=True", buf.getvalue())
            self.assertIn("path_filterable=False", buf.getvalue())

    def test_unreadable_repo_is_error_row(self):
        buf = io.StringIO()
        with mock.patch.object(wa, "gh_lines", lambda path: None), \
                contextlib.redirect_stdout(buf):
            wa.main(["--repos", "r1", "--main-cancel"])
        self.assertIn("r1: ERROR", buf.getvalue())

    def test_fetch_failure_is_error_row(self):
        buf = io.StringIO()
        with mock.patch.object(wa, "gh_lines", lambda path: ["a.yml"]), \
                mock.patch.object(wa, "fetch", lambda repo, name: ""), \
                contextlib.redirect_stdout(buf):
            wa.main(["--repos", "r1", "--main-cancel"])
        self.assertIn("a.yml: ERROR", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
