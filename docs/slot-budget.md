# Slot budget (issue #26)

Decision record, measured 2026-12-21 (partial). Source: tuna-os/ci#26
(James direction, 2026-12-18), the maintainer ruling, and the successful
[`slot-budget` run 50813059982](https://github.com/tuna-os/ci/actions/runs/50813059982).
Its repository figures cover each included repository's latest 200 runs.
It did not include Tavern; Tavern's jobs/run comes from the later
[run 50864258816](https://github.com/tuna-os/ci/actions/runs/50864258816)
(2026-12-21, latest 300 runs per repo, also partial). Hosted
runner-minutes are partial-sample sums, not seven-day totals.
Concurrency figures are observations from the capped sample, not
complete org-wide measurements.
The table is filled from the `slot-budget` workflow (`workflow_dispatch`
or the weekly Monday run). Markdown, JSON, and job-detail reports are
uploaded as the `slot-budget` artifact on each run and retained for 90
days. The run date and Actions run ID identify each report.
Headline figures are also published as run annotations: per-repo jobs/run
and hosted runner-minutes, setup timing, and the sampled repositories'
concurrency (cap, peak and its time, time-weighted p95, headroom) with the
read-error count. They are readable without authentication through the public
[check-runs annotations API](https://docs.github.com/en/rest/checks/runs#list-check-run-annotations).

## Principle

Matrix sharding spends job slots against the 180 concurrent hosted-job
cap. Order of preference for a long job:

1. Internal parallelism on one runner (nextest/cargo, pytest-xdist,
   gradle `--parallel`), when its CPU profile is single-core-bound.
2. A larger runner (one slot, compute pool) or a self-hosted runner
   (karnataka/bihar, zero hosted slots; trusted work only, see
   [../AGENTS.md](../AGENTS.md)). Use these when the job is CPU-saturated.
3. Matrix shards last.

Related: [job-fanout.md](job-fanout.md) (fewer, bigger jobs),
[larger-runner-trial.md](larger-runner-trial.md),
[sharding-candidates.md](sharding-candidates.md) (ci#25).

## GUI-lane exception

GUI/session lanes (tuna-desktop gtk-shell/journey,
[tuna-desktop#2052](https://github.com/tuna-os/tuna-desktop/issues/2052)
pattern; marlin-vm, desktop-proofs) can justify separate runners: each
needs its own compositor/display on a 4 vCPU standard runner.

Condition: shards stay only while complete concurrency measurements
show the peak is under the cap with headroom. **Proposal:**
15% headroom, i.e. p95 concurrency <= ~153 of 180.

Finding, 2026-12-21 (partial observed sample): the sample's
time-weighted p95 was 84 and its observed peak was 179 of 180 at
2026-12-21T03:49:15Z. Because concurrency was calculated from capped
repository samples, these figures may omit concurrent jobs and do not
establish org-wide p95, peak, or headroom. They do not establish whether
current GUI shards may stay or whether new shards are safe; defer that
decision until concurrency is measured from complete data. After slot
savings from ci#17 and ci#20-#24, first places to investigate are the
largest sampled repo p90 fan-outs: tuna-desktop (50 jobs/run) and
escape-hatch (47 jobs/run; PR workflow p90 49, median 47).

## Slot-saving work relevant to GUI lanes

- [ci#17](https://github.com/tuna-os/ci/issues/17) gate-first
- [ci#20](https://github.com/tuna-os/ci/issues/20) label duplicates
- [ci#21](https://github.com/tuna-os/ci/issues/21) lint consolidation
- [ci#22](https://github.com/tuna-os/ci/issues/22) spindle fan-out
- [ci#23](https://github.com/tuna-os/ci/issues/23) / [ci#24](https://github.com/tuna-os/ci/issues/24) cache

## Slot budget

| repo | jobs/run before (median / p90) | jobs/run after | hosted runner-min (partial sample; latest 200 runs) | observed-sample concurrency (incomplete) | date | source / coverage |
|---|---:|---|---:|---|---|---|
| observed sample | n/a | | n/a | peak 179 of 180 at 2026-12-21T03:49:15Z; time-weighted p95 84 (not org-wide) | 2026-12-21 | [slot-budget run 50813059982](https://github.com/tuna-os/ci/actions/runs/50813059982); partial, capped job sample |
| escape-hatch | 1 / 47 | | 2,521.9 | | 2026-12-21 | [slot-budget run 50813059982](https://github.com/tuna-os/ci/actions/runs/50813059982); partial (latest 200 runs per repo) |
| gtk-office-suite | 3 / 11 | | 4,191.3 | | 2026-12-21 | [slot-budget run 50813059982](https://github.com/tuna-os/ci/actions/runs/50813059982); partial (latest 200 runs per repo) |
| installer | 3 / 12 | | 1,269.3 | | 2026-12-21 | [slot-budget run 50813059982](https://github.com/tuna-os/ci/actions/runs/50813059982); partial (latest 200 runs per repo) |
| spindle | 2 / 16 | | 3,966.5 | | 2026-12-21 | [slot-budget run 50813059982](https://github.com/tuna-os/ci/actions/runs/50813059982); partial (latest 200 runs per repo) |
| tuna-desktop | 2 / 50 | | 18,343.4 | | 2026-12-21 | [slot-budget run 50813059982](https://github.com/tuna-os/ci/actions/runs/50813059982); partial (latest 200 runs per repo) |
| tuna-mail | 1 / 6 | | 2,646.7 | | 2026-12-21 | [slot-budget run 50813059982](https://github.com/tuna-os/ci/actions/runs/50813059982); partial (latest 200 runs per repo) |
| tunaOS | 2 / 16 | | 8,351.6 | | 2026-12-21 | [slot-budget run 50813059982](https://github.com/tuna-os/ci/actions/runs/50813059982); partial (latest 200 runs per repo) |
| tunaos-packages | 3 / 12 | | 3,391.7 | | 2026-12-21 | [slot-budget run 50813059982](https://github.com/tuna-os/ci/actions/runs/50813059982); partial (latest 200 runs per repo) |
| Tavern | 1 / 3 | | gap | | 2026-12-21 | [slot-budget run 50864258816](https://github.com/tuna-os/ci/actions/runs/50864258816); partial (latest 300 runs per repo); hosted runner-min not recorded in-repo |

Except for Tavern, the rows keep run 50813059982 as the "before"
snapshot. Run 50864258816 also has newer jobs/run figures for the other
repos (for example p90 42 for escape-hatch and 7 for tunaOS); see
[fanout-audit.md](fanout-audit.md).

The separate 2026-12-17 wall-time baseline is recorded in
[measurement.md](measurement.md) and the historical audit/context in
[fanout-audit.md](fanout-audit.md); it is not part of the 2026-12-21
hosted runner-minute sample. "After" cells are empty: no after-numbers
exist yet.

## Remaining

- Record after-numbers once ci#17 and ci#20-#24 land.
- Track per-candidate internal-parallelism, larger-runner or self-hosted
  trials in ci#25.
- Record Tavern's hosted runner-minutes (its jobs/run is measured).
- Run the [complete-window concurrency](#complete-window-concurrency)
  measurement and use it for the GUI-lane headroom gate.

## Complete-window concurrency

Dispatch `slot-budget.yml` with an uncapped, short window:

```sh
gh workflow run slot-budget.yml --repo tuna-os/ci --ref main \
  -f days=1 -f max_runs_per_repo=0 -f budget_minutes=70
```

Read the `slot-budget status` annotation. Use its concurrency figures for
the GUI-lane headroom gate only if it says `partial: no` and
`truncated: no`. Even then it is a lower bound on org-wide concurrency,
because the fetch leaves out:

- repositories not in `DEFAULT_REPOS` (`scripts/slot-budget.py`);
- runs still in progress at dispatch (it lists completed runs only);
- runs created before the window whose jobs were still running inside it
  (it selects runs by creation date);
- jobs from earlier attempts of a rerun (the jobs API returns the latest
  attempt by default).

With `days=1` (yesterday and today so far, UTC) the two window edges are a
large share of the window, and long runs are the most likely to be missed.

## Running the measurement

To fill the table (read-only, needs `gh`; exit 2 on partial read errors):

```sh
# one fetch, three outputs (this is what the workflow runs)
scripts/slot-budget.py --org tuna-os --days 7 \
  --out-md slot-budget.md --out-json slot-budget.json \
  --dump-jobs slot-budget-jobs.jsonl
# re-render later from the dump, identical report, no API calls
scripts/slot-budget.py --jobs-file slot-budget-jobs.jsonl > slot-budget.md
```

`--dump-jobs` appends each record as fetched (flushed per repo), so a
run that is cut short still leaves a usable JSONL; the workflow uploads
it as an artifact. Progress goes to stderr (per repo, then every 100
runs). Rate-limit responses (`rate limit` in the `gh` error) are
retried with 10/30/60s backoff; other failures are not.
`--max-runs-per-repo N` (default 0 = all) caps the jobs calls per repo;
truncation is recorded as an error, written to the dump, and the report
is headed "PARTIAL RESULTS" (exit 2).
GitHub returns at most 1,000 runs per list query. A day that reaches this
cap is fetched again by hour; an hour that still reaches it is recorded
as truncated in the same way. The hourly step is skipped when
`--max-runs-per-repo` already truncates that repo.

It reports per-repo/workflow runs, hosted jobs, jobs/run (median, p90),
hosted runner-minutes, org-wide peak concurrency with its timestamp,
p95 concurrency and headroom vs `--cap 180`. Self-hosted jobs are
excluded. Offline: `--jobs-file jobs.jsonl`.
