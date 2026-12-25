import contextlib, datetime as dt, importlib.util, io, pathlib, unittest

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
        api = Api()

        def fail(path, key):
            if path.startswith("orgs/"):
                return [{"name": "secret", "archived": False}]
            raise wd.GhError("HTTP 403")
        api.list = fail
        rc, out = watch(api)
        self.assertEqual(rc, 2)
        self.assertIn("secret: HTTP 403", out)


if __name__ == "__main__":
    unittest.main()
