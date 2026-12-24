import pathlib, subprocess, tempfile, unittest

S = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "buzzsaw-snapshot.sh"
ENV = {"PATH": "/usr/bin:/bin"}


def run(*a):
    return subprocess.run(["bash", str(S), *a], capture_output=True, text=True, env=ENV)


class Snapshot(unittest.TestCase):
    def test_help(self):
        r = run("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--dry-run", r.stdout)

    def test_dry_run_default_repos_read_only(self):
        r = run("--dry-run", "--end", "2026-12-18", "--days", "7")
        self.assertEqual(r.returncode, 0, r.stderr)
        for repo in ("tuna-os/tuna-desktop", "tuna-os/tunaOS", "tuna-os/gtk-office-suite"):
            self.assertIn(f"buzzsaw measure --repo {repo}", r.stdout)
            self.assertIn(f"buzzsaw diagnose --repo {repo}", r.stdout)
        self.assertIn("2026-12-11", r.stdout)
        for banned in ("--apply", "queue run", "unstick"):
            self.assertNotIn(banned, r.stdout)

    def test_bad_args(self):
        self.assertNotEqual(run("--days", "x").returncode, 0)
        self.assertNotEqual(run("--bogus").returncode, 0)


class Retry(unittest.TestCase):
    """A failed buzzsaw command is retried once; only a failed retry is rc=2."""

    def go(self, stub_body, delay="0"):
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            stub = d / "stub"
            stub.write_text("#!/bin/bash\n" + stub_body.replace("@D", str(d)))
            stub.chmod(0o755)
            r = subprocess.run(
                ["bash", str(S), "--repos", "o/r", "--end", "2026-12-18",
                 "--out-dir", str(d / "out")],
                capture_output=True, text=True,
                env={**ENV, "BUZZSAW_BIN": str(stub), "BUZZSAW_RETRY_DELAY": delay})
            out = d / "out" / "2026-12-18"
            return r, sorted(p.name for p in out.iterdir()) if out.exists() else [], out

    def test_fail_once_then_succeed(self):
        r, files, out = self.go(
            'n=@D/$1.n; c=$(cat $n 2>/dev/null || echo 0); echo $((c+1)) > $n\n'
            '[ "$c" -ge 1 ] && { echo ok; exit 0; }\necho boom >&2; exit 1\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("o_r.measure.err.1", files)
        self.assertIn("o_r.diagnose.err.1", files)

    def test_always_fails_exits_2(self):
        r, files, _ = self.go("echo boom >&2; exit 1\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("o_r.measure.err.1", files)

    def test_success_has_no_retry_file(self):
        r, files, _ = self.go("echo ok\n")
        self.assertEqual(r.returncode, 0)
        self.assertFalse([f for f in files if f.endswith(".err.1")])

    def test_estimated_report_says_so_first(self):
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "out"
            for body, first in (
                ("echo table; echo 'estimate: 592 of 892 runs (66.4%) were timed as one job'",
                 "ESTIMATE, do not compare with other snapshots. 592 of 892 runs (66.4%)"),
                ("echo table", "table"),
            ):
                stub = pathlib.Path(d) / "stub"
                stub.write_text("#!/bin/bash\n" + body + "\n")
                stub.chmod(0o755)
                r = subprocess.run(
                    ["bash", str(S), "--repos", "o/r", "--end", "2026-12-18", "--out-dir", str(out)],
                    capture_output=True, text=True, env={**ENV, "BUZZSAW_BIN": str(stub)})
                self.assertEqual(r.returncode, 0, r.stderr)
                text = (out / "2026-12-18" / "o_r.measure.txt").read_text()
                self.assertTrue(text.startswith(first), text)
                self.assertIn("table", text)
                self.assertEqual("::warning::" in r.stderr, first != "table")

    def test_bad_delay_exits_64(self):
        self.assertEqual(self.go("echo ok\n", delay="abc")[0].returncode, 64)


class BuildRefPin(unittest.TestCase):
    """The build step must refuse anything but a full 40-hex commit SHA."""

    def step(self):
        wf = (S.parent.parent / ".github/workflows/buzzsaw-snapshot.yml").read_text()
        body = wf.split("name: Build buzzsaw at pinned ref", 1)[1].split("run: |\n", 1)[1]
        body = body.split("\n      - ", 1)[0]
        return "\n".join(l[10:] for l in body.splitlines())

    def run_ref(self, ref):
        # Stub git so an accepted ref never touches the network.
        script = "git() { echo STUB-GIT; exit 0; }\n" + self.step()
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                              env={**ENV, "BUZZSAW_REF": ref, "RUNNER_TEMP": "/tmp"})

    def test_rejects_unpinned_refs(self):
        for ref in ("main", "v1.0.0", "abc1234", "A" * 40, "a" * 39, "a" * 41):
            r = self.run_ref(ref)
            self.assertEqual(r.returncode, 1, ref)
            self.assertIn("40-char", r.stdout)

    def test_accepts_full_sha_and_skips_unset(self):
        self.assertIn("STUB-GIT", self.run_ref("a" * 40).stdout)
        r = self.run_ref("")
        self.assertEqual(r.returncode, 0)
        self.assertIn("empty", r.stdout)

    def test_defaults_to_pinned_sha(self):
        wf = (S.parent.parent / ".github/workflows/buzzsaw-snapshot.yml").read_text()
        self.assertIn(
            "BUZZSAW_REF: ${{ vars.BUZZSAW_REF || 'c3a1c62e8396129e301ecc1bdc169d426921ee0c' }}", wf)


if __name__ == "__main__":
    unittest.main()
