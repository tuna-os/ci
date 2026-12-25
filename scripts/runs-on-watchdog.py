#!/usr/bin/env python3
"""Cancel runs whose RunsOn jobs never got a machine (issue #165).

A run qualifies when every unfinished job is queued and asks for a
`runs-on=` runner, and no other job of the run has started or ended for
90 minutes. A run with a job in progress is never touched.

On attempt 1 it cancels the run and reruns it (rerun-failed-jobs, which
takes the cancelled jobs and also any that had failed). On a later attempt
it only cancels and reports that the jobs were lost.

Usage: runs-on-watchdog.py [--repos a,b]     dry run: report, change nothing
       runs-on-watchdog.py --apply           cancel and rerun (needs
                                             Actions write on the repos)
Needs `gh`. Stdlib only. Prints markdown for the job summary. Exit 1 when
a cancel or rerun failed, 3 when something could not be read (2 is what
Python and argparse use when the script cannot start).
"""
import argparse, datetime as dt, json, subprocess, sys, time

ORG = "tuna-os"
LIMIT = dt.timedelta(minutes=90)
CANCEL_POLLS, POLL_SECONDS = 30, 10
ABOUT_RUNSON = """
### Why RunsOn loses jobs (not confirmed; AWS logs not read)
- Upstream [runs-on/runs-on/issues/597](https://github.com/runs-on/runs-on/issues/597) (open):
  after its launch retries run out, the job stays queued. See
  docs/runs-on-aws.md, "Jobs that stay queued", for what was checked."""


class GhError(Exception):
    """GitHub could not be read or changed."""


class Gh:
    def _run(self, *args):
        try:
            p = subprocess.run(["gh", "api", *args], capture_output=True,
                               text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise GhError(f"gh did not run: {e}") from e
        if p.returncode:
            raise GhError((p.stderr or p.stdout).strip()[:300])
        return p.stdout

    def list(self, path, key):
        """Every item of a paginated list; key None for a bare array."""
        jq = f".{key or ''}[]|tojson"
        # --jq prints each tojson string as one line of JSON.
        out = self._run("--paginate", path, "--jq", jq)
        return [self._parse(x) for x in out.splitlines() if x.strip()]

    def get(self, path):
        return self._parse(self._run(path))

    @staticmethod
    def _parse(text):
        try:
            return json.loads(text)
        except ValueError as e:
            raise GhError(f"reply is not JSON: {text[:100]}") from e

    def post(self, path):
        self._run("-X", "POST", path)


def ts(text):
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def lost_jobs(jobs, now):
    """The queued jobs of a lost run, or [] if the run must be left alone."""
    waiting = [j for j in jobs if j["status"] != "completed"]
    if not waiting or not all(
            j["status"] == "queued"
            and any(x.startswith("runs-on=") for x in j["labels"])
            for j in waiting):
        return []
    # A waiting job's started_at is not a start; only its creation counts.
    times = [j["created_at"] for j in waiting]
    times += [j.get(k) for j in jobs if j["status"] == "completed"
              for k in ("started_at", "completed_at")]
    return waiting if now - max(ts(t) for t in times if t) > LIMIT else []


def open_runs(api, repo, now):
    """Unfinished runs old enough to hold a job queued for too long."""
    runs = {}
    for status in ("queued", "in_progress"):
        for r in api.list(f"repos/{ORG}/{repo}/actions/runs?status={status}"
                          "&per_page=100", "workflow_runs"):
            if now - ts(r["created_at"]) > LIMIT:
                runs[r["id"]] = r
    return list(runs.values())


def run_jobs(api, repo, run_id):
    return api.list(f"repos/{ORG}/{repo}/actions/runs/{run_id}/jobs"
                    "?filter=latest&per_page=100", "jobs")


def act(api, repo, run, now, sleep):
    """Cancel, and on attempt 1 rerun. Returns what was done."""
    path = f"repos/{ORG}/{repo}/actions/runs/{run['id']}"
    # Look again just before cancelling: a machine may have arrived.
    if not lost_jobs(run_jobs(api, repo, run["id"]), now):
        return "left alone: it moved while being checked"
    again = run["run_attempt"] > 1
    try:
        api.post(f"{path}/cancel")
    except GhError as e:
        # A request that timed out may still have reached GitHub.
        hint = "" if again else ": if it is cancelled, rerun it by hand"
        raise GhError(f"cancel failed, check the run{hint} ({e})") from e
    if again:
        return "cancelled; lost again after a rerun, so not rerun"
    try:
        rerun_when_done(api, path, sleep)
    except GhError as e:
        raise GhError(f"cancelled but not rerun: rerun it by hand ({e})") from e
    return "cancelled and rerun"


def rerun_when_done(api, path, sleep):
    last = "the run did not finish"
    for _ in range(CANCEL_POLLS):
        try:
            if api.get(path)["status"] == "completed":
                break
        except GhError as e:
            last = str(e)  # may pass: ask again
        sleep(POLL_SECONDS)
    else:
        raise GhError(last)
    api.post(f"{path}/rerun-failed-jobs")


def main(argv=None, api=None, now=None, sleep=time.sleep):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repos", help="comma-separated; default: all of the org")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    api, now = api or Gh(), now or dt.datetime.now(dt.timezone.utc)
    unread, failed, found = [], [], 0
    print(f"## RunsOn watchdog ({'apply' if a.apply else 'dry run'})")
    try:
        repos = a.repos.split(",") if a.repos else sorted(
            r["name"] for r in api.list(f"orgs/{ORG}/repos?per_page=100", None)
            if not r["archived"])
    except GhError as e:
        repos, unread = [], [f"list of repositories: {e}"]
    read = 0
    for repo in repos:
        try:
            runs = open_runs(api, repo, now)
        except GhError as e:
            # 404 too: GitHub answers it when the token has no access.
            unread.append(f"{repo}: {e}")
            continue
        read += 1
        for run in runs:
            try:
                lost = lost_jobs(run_jobs(api, repo, run["id"]), now)
            except GhError as e:
                unread.append(f"{repo} run {run['id']}: {e}")
                continue
            if not lost:
                continue
            found += 1
            what = ("would cancel and rerun" if run["run_attempt"] == 1
                    else "would cancel (lost again)")
            if a.apply:
                # Printed first: the job may be killed while it waits.
                print(f"- {repo}: cancelling {run['html_url']}", flush=True)
                try:
                    what = act(api, repo, run, now, sleep)
                except GhError as e:
                    what = f"FAILED: {e}"
                    failed.append(run["id"])
            names = ", ".join(f"`{j['name']}`" for j in lost)
            print(f"- {repo} [run {run['id']}]({run['html_url']}) attempt "
                  f"{run['run_attempt']}: {what}. Queued: {names}")
    print(f"\n{found} lost run(s); {read} of {len(repos)} repositories read.")
    if not a.repos:
        print("The list holds only repositories the token can see: private "
              "repositories are not checked unless the token is granted "
              "access to them (github.token is not).")
    for line in unread:
        print(f"- could not read {line}")
    print(ABOUT_RUNSON)
    return 1 if failed else 3 if unread else 0


if __name__ == "__main__":
    sys.exit(main())
