# Slot budget (issue #26)

Decision record, 2026-12-20. Source: tuna-os/ci#26 (James direction,
2026-12-18) and the maintainer ruling on it. Figures in the table are
**unverified**: quoted from existing docs, not re-measured.
The table is filled from the `slot-budget` workflow's artifact
(`workflow_dispatch` or the weekly Monday run).
The Markdown, JSON, and job-detail reports are uploaded as the
`slot-budget` artifact on each workflow run and retained for 90 days.
The run date and Actions run ID identify each dated setup-timing report.
Headline per-repo jobs/run and setup-timing figures are also published as
run annotations, readable without authentication through the public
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
pattern; marlin-vm, desktop-proofs) may keep separate runners: each
needs its own compositor/display on a 4 vCPU standard runner.

Condition: shards stay only while the measured peak is under the cap
with headroom. **Proposal, to revisit after the first measurement:**
15% headroom, i.e. p95 concurrency <= ~153 of 180.

## Slot-saving sources that fund GUI lanes

- [ci#17](https://github.com/tuna-os/ci/issues/17) gate-first
- [ci#20](https://github.com/tuna-os/ci/issues/20) label duplicates
- [ci#21](https://github.com/tuna-os/ci/issues/21) lint consolidation
- [ci#22](https://github.com/tuna-os/ci/issues/22) spindle fan-out
- [ci#23](https://github.com/tuna-os/ci/issues/23) / [ci#24](https://github.com/tuna-os/ci/issues/24) cache

## Slot budget

| repo | jobs/run before | jobs/run after | hosted runner-min/day | contribution to peak | date | source |
|---|---|---|---|---|---|---|
| org-wide | unverified: n/a | | unverified: ~117 runner-h/day (~7,000 min) | unverified: ~136 of 180 at peak | 2026-12-18 | [sharding-candidates.md](sharding-candidates.md) (peak, from ci#25); [measurement.md](measurement.md) baseline (hanthor/dotfiles#498, 2026-12-10..17) |
| tuna-desktop | unverified: n/a | | unverified: ~2,300 (16,147 min/week) | | 2026-12-17 | [measurement.md](measurement.md) baseline |
| tunaos-packages | unverified: n/a | | unverified: ~1,330 (9,331 min/week) | | 2026-12-17 | [measurement.md](measurement.md) baseline |
| tuna-mail | unverified: n/a | | unverified: ~1,010 (7,091 min/week) | | 2026-12-17 | [measurement.md](measurement.md) baseline |
| escape-hatch | unverified: n/a | | unverified: ~800 (5,584 min/week) | | 2026-12-17 | [measurement.md](measurement.md) baseline |
| gtk-office-suite | unverified: n/a | | unverified: ~520 (3,657 min/week) | | 2026-12-17 | [measurement.md](measurement.md) baseline |
| spindle | unverified: n/a | | unverified: ~460 (3,206 min/week) | | 2026-12-17 | [measurement.md](measurement.md) baseline |

Baseline minutes are run wall time (not hosted job-minutes) divided by
7. "After" cells are empty: no after-numbers exist yet.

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

It reports per-repo/workflow runs, hosted jobs, jobs/run (median, p90),
hosted runner-minutes, org-wide peak concurrency with its timestamp,
p95 concurrency and headroom vs `--cap 180`. Self-hosted jobs are
excluded. Offline: `--jobs-file jobs.jsonl`.
