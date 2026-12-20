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


if __name__ == "__main__":
    unittest.main()
