import contextlib, datetime as dt, importlib.util, io, os, pathlib, subprocess
import tempfile, unittest

try:
    import yaml
except ImportError:
    yaml = None

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "runs-on-watchdog.py"
_s = importlib.util.spec_from_file_location("runs_on_watchdog", _p)
wd = importlib.util.module_from_spec(_s)
_s.loader.exec_module(wd)

NOW = dt.datetime(2026, 12, 24, 23, 0, tzinfo=dt.timezone.utc)


def at(minutes_ago):
    return (NOW - dt.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def job(status="queued", created=600, started=None, ended=None,
        label="runs-on=1/runner=kvm-amd64", name="e2e"):
    return {"name": name, "status": status, "labels": [label],
            "created_at": at(created),
            "started_at": None if started is None else at(started),
            "completed_at": None if ended is None else at(ended)}


DONE = job("completed", started=500, ended=283, name="done")


class Lost(unittest.TestCase):
    def names(self, *jobs):
        return [j["name"] for j in wd.lost_jobs(list(jobs), NOW)]

    def test_queued_long_after_the_last_other_job(self):
        self.assertEqual(self.names(DONE, job()), ["e2e"])

    def test_90_minutes_count_from_the_last_other_job_ending_or_starting(self):
        for other in (job("completed", started=500, ended=89),
                      job("completed", started=89, ended=None)):
            self.assertEqual(self.names(other, job()), [])
        self.assertEqual(self.names(job("completed", ended=91), job()), ["e2e"])

    def test_a_job_queued_late_counts_from_its_own_creation(self):
        self.assertEqual(self.names(DONE, job(created=30)), [])

    def test_never_with_a_job_in_progress(self):
        self.assertEqual(self.names(job("in_progress", started=500), job()), [])

    def test_only_runs_on_jobs(self):
        hosted = job(label="ubuntu-latest")
        self.assertEqual(self.names(DONE, hosted), [])
        self.assertEqual(self.names(job(), hosted), [])
        self.assertEqual(self.names(job(), job("waiting")), [])
        self.assertEqual(self.names(DONE), [])


class Api:
    """Fixture GitHub: one repository with one run."""

    def __init__(self, attempt=1, jobs=(DONE, job()), later=None):
        self.run = {"id": 7, "run_attempt": attempt, "created_at": at(600),
                    "html_url": "https://example.test/7", "status": "queued"}
        self.jobs, self.later, self.posts = list(jobs), later, []
        self.reads = 0

    def list(self, path, key):
        if path.startswith("orgs/"):
            return [{"name": "tunaOS", "archived": False}]
        if key == "jobs":
            self.reads += 1
            return self.later if self.later and self.reads > 1 else self.jobs
        return [self.run] if "status=queued" in path else []

    def get(self, path):
        done = any(p.endswith("/cancel") for p in self.posts)
        return {**self.run, "status": "completed" if done else "queued"}

    def post(self, path):
        self.posts.append(path.removeprefix("repos/tuna-os/tunaOS/actions/runs/"))


def watch(api, *argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = wd.main(list(argv), api=api, now=NOW, sleep=lambda s: None)
    return rc, out.getvalue()


class Main(unittest.TestCase):
    def test_dry_run_is_the_default_and_writes_nothing(self):
        api = Api()
        rc, out = watch(api)
        self.assertEqual((rc, api.posts), (0, []))
        self.assertIn("would cancel and rerun", out)
        self.assertIn("https://example.test/7", out)
        self.assertIn("runs-on/issues/597", out)

    def test_first_attempt_is_cancelled_and_rerun(self):
        api = Api()
        self.assertEqual(watch(api, "--apply")[0], 0)
        self.assertEqual(api.posts, ["7/cancel", "7/rerun-failed-jobs"])

    def test_lost_again_is_only_cancelled(self):
        api = Api(attempt=2)
        rc, out = watch(api, "--apply")
        self.assertEqual((rc, api.posts), (0, ["7/cancel"]))
        self.assertIn("lost again", out)

    def test_a_job_that_started_meanwhile_saves_the_run(self):
        api = Api(later=[job("in_progress", started=0)])
        self.assertEqual(watch(api, "--apply")[0], 0)
        self.assertEqual(api.posts, [])

    def test_unreadable_repository_is_reported(self):
        for error in ("gh: Forbidden (HTTP 403)", "gh: Not Found (HTTP 404)"):
            api = Api()

            def fail(path, key):
                raise wd.GhError(error)
            api.list = fail
            rc, out = watch(api, "--repos", "typo")
            self.assertEqual(rc, 3, error)
            self.assertIn(f"could not read typo: {error}", out)
            self.assertIn("0 of 1 repositories read", out)

    def test_one_unreadable_run_does_not_hide_the_others(self):
        api = Api()
        gone = {**api.run, "id": 404}
        listing = api.list

        def fake(path, key):
            if "/runs/404/jobs" in path:
                raise wd.GhError("gh: Not Found (HTTP 404)")
            if "status=queued" in path:
                return [gone, api.run]
            return listing(path, key)
        api.list = fake
        rc, out = watch(api)
        self.assertEqual(rc, 3)
        self.assertIn("could not read tunaOS run 404", out)
        self.assertIn("https://example.test/7", out)

    def test_says_that_unlisted_repositories_are_not_checked(self):
        out = watch(Api())[1]
        self.assertIn("private repositories are not checked", out)
        self.assertIn("unless the token is granted", out)


class AfterCancel(unittest.TestCase):
    def failing(self, method, match, times=99):
        """An Api whose `method` raises for paths holding `match`."""
        api, left = Api(), [times]
        real = getattr(api, method)

        def fake(path):
            if match in path and left[0]:
                left[0] -= 1
                raise wd.GhError("gh: Server Error (HTTP 502)")
            return real(path)
        setattr(api, method, fake)
        return api

    def test_failed_rerun_says_to_rerun_by_hand(self):
        for method, match in (("post", "/rerun-failed-jobs"), ("get", "/7")):
            rc, out = watch(self.failing(method, match), "--apply")
            self.assertEqual(rc, 1)
            self.assertIn("cancelled but not rerun: rerun it by hand", out)
            self.assertIn("HTTP 502", out)

    def test_one_failed_poll_does_not_stop_the_rerun(self):
        api = self.failing("get", "/7", times=1)
        self.assertEqual(watch(api, "--apply")[0], 0)
        self.assertEqual(api.posts, ["7/cancel", "7/rerun-failed-jobs"])

    def test_failed_cancel_may_have_gone_through(self):
        rc, out = watch(self.failing("post", "/cancel"), "--apply")
        self.assertEqual(rc, 1)
        self.assertIn("if it is cancelled, rerun it by hand", out)

    def test_run_is_named_before_it_is_cancelled(self):
        # A job killed while waiting must still leave the run's address.
        api = Api()

        def killed(path):
            raise KeyboardInterrupt
        api.get = killed
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                self.assertRaises(KeyboardInterrupt):
            wd.main(["--apply"], api=api, now=NOW, sleep=lambda s: None)
        self.assertIn("cancelling https://example.test/7", out.getvalue())


class Client(unittest.TestCase):
    def test_a_reply_that_is_not_json_is_a_gh_error(self):
        gh = wd.Gh()
        gh._run = lambda *args: "<html>"
        with self.assertRaises(wd.GhError):
            gh.get("x")
        with self.assertRaises(wd.GhError):
            gh.list("x", None)



@unittest.skipUnless(yaml, "needs PyYAML")
class Workflow(unittest.TestCase):
    def setUp(self):
        path = _p.parent.parent / ".github" / "workflows" / "runs-on-watchdog.yml"
        self.flow = yaml.safe_load(path.read_text())
        self.job = self.flow["jobs"]["watchdog"]
        self.token, self.watch = self.job["steps"][-2:]

    def test_app_token_only_with_the_variable_and_on_main(self):
        self.assertEqual(self.token["id"], "app")
        self.assertEqual(self.token["if"],
                         "vars.RUNS_ON_WATCHDOG_APP_ID != '' && "
                         "github.ref == 'refs/heads/main'")
        self.assertEqual(self.token["uses"],
                         "actions/create-github-app-token@"
                         "fee1f7d63c2ff003460e3d139729b119787bc349")
        self.assertEqual(self.token["with"], {
            "app-id": "${{ vars.RUNS_ON_WATCHDOG_APP_ID }}",
            "private-key": "${{ secrets.RUNS_ON_WATCHDOG_PRIVATE_KEY }}",
            "owner": "tuna-os",
            "permission-actions": "write",
            "permission-metadata": "read"})

    def test_only_main_gets_the_environment_that_holds_the_app_key(self):
        # The `if` on a step is in a file any branch can edit. The
        # environment's branch policy is what keeps the key on main.
        self.assertEqual(
            self.job["environment"],
            "${{ github.ref == 'refs/heads/main' && "
            "'runs-on-watchdog' || '' }}")

    def test_a_failed_token_does_not_fall_back_to_a_dry_run(self):
        self.assertNotIn("continue-on-error", self.token)
        self.assertNotIn("if", self.watch)

    def test_apply_and_the_app_token_go_together(self):
        self.assertEqual(self.watch["env"], {
            "GH_TOKEN": "${{ steps.app.outputs.token || github.token }}",
            "APPLY": "${{ steps.app.outputs.token && '--apply' || '' }}"})
        self.assertEqual(self.job["permissions"],
                         {"actions": "read", "contents": "read"})
        # YAML 1.1 reads the key `on` as true.
        self.assertEqual(set(self.flow[True]), {"schedule", "workflow_dispatch"})

    def test_script_gets_apply_only_when_set_and_exit_codes_stay(self):
        for apply, rc, want in (("", 0, 0), ("--apply", 0, 0),
                                ("--apply", 1, 1), ("", 3, 0)):
            with tempfile.TemporaryDirectory() as tmp:
                fake = pathlib.Path(tmp, "python3")
                fake.write_text(f'#!/bin/sh\necho "$@"\nexit {rc}\n')
                fake.chmod(0o755)
                summary = pathlib.Path(tmp, "summary")
                env = {"PATH": f"{tmp}:{os.environ['PATH']}", "APPLY": apply,
                       "GITHUB_STEP_SUMMARY": str(summary)}
                p = subprocess.run(["bash", "-e", "-c", self.watch["run"]],
                                   env=env, capture_output=True, text=True)
                args = f"-I -u scripts/runs-on-watchdog.py {apply}".strip()
                self.assertEqual(p.returncode, want, p.stderr)
                self.assertEqual(summary.read_text().strip(), args)


if __name__ == "__main__":
    unittest.main()
