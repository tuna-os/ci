# Overflow routing: hosted runners first, bihar when they queue

A job that opts in runs on a GitHub-hosted runner by default. While hosted
runners are backed up and bihar is healthy, new pull request jobs run on the
`tuna-ci-bihar` scale set instead. The workflow is the same on both sides;
only `runs-on` differs. Karnataka is never a target.

Pilot: `helper / build` and `scripts / test` in tuna-os/escape-hatch
([#500](https://github.com/tuna-os/escape-hatch/pull/500)).

## The variable

Each opted-in repository has an Actions variable, `CI_OVERFLOW`:

| Value | Effect |
|---|---|
| unset or `hosted` | Every job is hosted. |
| a UTC hour, such as `2026-12-21T21` | Pull requests last pushed in that hour may use bihar. |
| anything else, such as `off` | Every job is hosted, and the router leaves the variable alone. |

The hour is a lease. The router renews it while it wants jobs on bihar. If the
router or its host dies, the value stops matching at the next hour, so new
pushes go back to hosted by themselves.

## Opt a repository in

1. Pick jobs that need no secrets, KVM, `container:` or Docker daemon, macOS or
   Windows, and only tools in
   [runners/bihar/Containerfile](../runners/bihar/Containerfile). bihar has a
   slow uplink: avoid large uploads. Release and publish jobs stay hosted.
2. Set `runs-on` to exactly this, changing only the hosted label at the end:

   ```yaml
   runs-on: ${{ github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository && vars.CI_OVERFLOW && startsWith(github.event.pull_request.updated_at, vars.CI_OVERFLOW) && 'tuna-ci-bihar' || 'ubuntu-24.04' }}
   ```

   The second condition keeps fork pull requests hosted whatever the variable
   says. Pushes, merge groups, schedules and dispatches are always hosted.
3. Copy
   [`scripts/ci-overflow.test.mjs`](https://github.com/tuna-os/escape-hatch/blob/main/scripts/ci-overflow.test.mjs)
   from escape-hatch, set `REPO`, and run it in CI on every workflow change. It
   fails if a workflow names the scale set any other way.
4. If the repository runs actionlint, add `tuna-ci-bihar` to its
   `self-hosted-runner.labels`.
5. Allow the repository on the runner side: add it to runner group
   `tuna-ci-bihar` (id 10), and to the list in
   [runners/bihar/job-started.sh](../runners/bihar/job-started.sh), which needs
   a new runner image. The hook also refuses fork pull requests. Today both
   allow tunaOS, ci, tuna-mail, escape-hatch and spindle.
6. Set `CI_OVERFLOW` by hand to the current hour (`date -u +%FT%H`), push, and
   check that the jobs pass on bihar. Set it back to `hosted`.
7. Add the repository to `repos` in
   [data/overflow-router.json](../data/overflow-router.json).

## The router

`scripts/overflow-router.py` runs one tick. Without `--apply` it only prints
what it would do.

**Hosted wait.** The median wait of recent hosted Linux jobs in each repository
of `probe_repos`, then the median over those repositories. One repository's
throttled matrix therefore does not look like a queue.

**bihar wait.** About 30 s with a free slot, 120 s when the scale set or the
node is full, or the age of the oldest job already queued there. The 30 s and
120 s are estimates until real runs replace them.

| Change | When |
|---|---|
| hosted to bihar | hosted wait is at least 120 s and bihar is at least 60 s quicker, for 2 ticks |
| bihar to hosted | hosted wait is under 60 s, or bihar is no quicker, for 2 ticks |
| to hosted at once, for at least 15 min | anything unhealthy, or a measurement failed |

Unhealthy means: the node is not Ready, is under pressure or is busy; the
listener is down or restarted within 5 minutes; a runner failed or is stuck; or
the API server would refuse a runner pod (tested with a server-side dry run).
State older than 15 minutes is discarded. The numbers are in the config file.

A tick makes about 25 GitHub API calls and stops if fewer than 1,500 remain.

### Run it

It needs `gh` with permission to write the variables, and `kubectl` with the
`karnataka-k3s` context and permission to create pods in `tuna-ci` (used only
for the dry run). As user units:

```ini
# ~/.config/systemd/user/overflow-router.service
[Service]
Type=oneshot
TimeoutStartSec=170
ExecStart=/usr/bin/python3 /path/to/ci/scripts/overflow-router.py --apply

# ~/.config/systemd/user/overflow-router.timer
[Timer]
OnCalendar=*:0/5
[Install]
WantedBy=timers.target
```

Leave out `--apply` for the first day and read the decisions with
`journalctl --user -u overflow-router`.

## Turn it off

- One repository: `gh variable set CI_OVERFLOW --body off -R tuna-os/<repo>`.
- Everywhere: stop the timer, then set each repository's variable to `hosted`.

`runs-on` is fixed once a job is queued. Jobs already waiting for bihar when it
breaks stay there: set the variable to `hosted`, cancel the run and re-run it.
The re-run reads the variable again and goes to hosted.
