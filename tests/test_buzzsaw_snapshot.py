import pathlib, subprocess, unittest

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
