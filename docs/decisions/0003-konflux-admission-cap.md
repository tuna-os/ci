# 0003 — Konflux: admission cap first

- **Status:** accepted, 2026-12-30 (proposed 2026-12-20; record only, no
  deploy or cluster change is part of it)
- **Issue:** [#67](https://github.com/tuna-os/ci/issues/67)
- **Reversibility:** reversible by a later numbered record.
- **Related:** [0001-build-farm.md](0001-build-farm.md),
  [../measurement.md](../measurement.md#konflux-admission-cap-baseline-2026-12-19-issue-67)

## Evidence (2026-12-19, 15:31 EST, from #67)

- 156 PipelineRuns that UTC day: 58 succeeded (57 pac-tuna-os, 1
  default-tenant), 39 running, 25 failed, 26 timeout, 8 completed.
- Finished 117; succeeded 58/117 (50%); timeouts 26 = 22% of finished,
  the largest non-success category.
- 39 running at once against a tuning-research starting cap of about 16
  (Kueue nominalQuota) for 128 GB + 64 GB nodes.
- Reading: a burst/admission problem, not throughput. Runs start,
  starve and time out.
- Sources: [#67 body](https://github.com/tuna-os/ci/issues/67); tuning
  research `research_notes/konflux-tuning-20261219-1754/report.md`
  (maintainer workspace, not in this repo); maintainer comments on #67,
  2026-12-20 00:15Z to 01:10Z (summarised below).

## Checklist weighed, in order

1. **Global admission cap (Kueue + tekton-kueue), first.** Cap 16 at
   switch-on (now 20, see below), priority push > PR. Live per
   tuna-os/cluster#5, #11, #12, #14.
   Queued time does not count against the timeout (verified by the
   maintainer on Tekton v1.6.0: pending run, `startTime` null until
   released; 20-run burst with 100s timeout, 20/20 succeeded, queued
   runs finished 136-145s after creation). The first switch-on
   (cluster#10) blocked every run because LimitRange defaults were
   added to Workloads under `BlockUndeclared`; reverted (#13), fixed
   with `quotaCheckStrategy: IgnoreUndeclared` (#14). Second switch-on
   cluster#15 merged 2026-12-20T01:08:26Z (exact go-live time and
   continuous label presence unverified). Choose this first: it addresses the
   measured cause and is the precondition for the rest.
2. **PaC per-repo concurrency limits.** Done in Kueue tokens
   (values at switch-on, since changed: installer 1, tunaos 1,
   gtk-office-suite 3, others 2, unknown 2, hand-made 4), because PaC v0.55 rejects cancel-in-progress together
   with `concurrency_limit`. Cancel-in-progress is already set on the
   default-branch `.tekton` runs of the listed repos.
3. **Namespace ResourceQuota + LimitRange.** Closed by tuna-os/cluster#29.
   Note the LimitRange interacts with Kueue (see item 1).
4. **taskRunSpecs right-sizing**, heavy builds pinned to karnataka. Closed
   as not planned in tuna-os/cluster#30.
5. **Cache in zot, read-only for PR runs.** Cluster side done in
   tuna-os/cluster#31. The pipeline switch was closed as not planned
   (tuna-os/tunaos#5929, duplicate of tuna-os/tunaos#5924): tunaOS has no
   `.tekton` image builds on its default branch to switch. See
   [../cache-strategy.md](../cache-strategy.md).
6. **Janitor.** Tekton TTL job (cluster#6) and PaC max-keep-runs 5
   (cluster#7) live; the rest (PVC cleanup, zot GC) closed as completed in
   tuna-os/cluster#32.
7. **Disk alert at 70%.** Closed as completed in tuna-os/cluster#33.
   karnataka disk pressure is also in [0002](0002-arc-revive-vs-rebuild.md).

The status of items 3-7 is as of 2026-12-30.

Manifests live in tuna-os/cluster, not here.

## Open items

- **PaC version-compatibility check:** PaC is v0.55.0; confirm that
  cancel-in-progress, `max-keep-runs` and the watcher's behaviour with
  Kueue-held (PipelineRunPending) runs stay compatible on PaC upgrades.
  Not done as a standing check.
- Is 16 the right cap? It was the research starting value and is no longer the
  setting. In tuna-os/cluster
  [`queues.yaml`](https://github.com/tuna-os/cluster/blob/d29193af05bb528744991409b5d4998e019e288c/infrastructure/tekton-kueue/queues.yaml)
  at `d29193a`, the pac-tuna-os total quota is 20
  `tekton.dev/pipelineruns`, and the per-repo quotas have changed too:
  cluster 2, hive-lite 2, installer 6, spindle 2, tunaos 8, tunaos-packages 3,
  other 2, light 6. The 2026-12-30 sample shows 0% timeouts with admission
  wait p90 0.0 min, but peak concurrent running is not recorded, so it does
  not show which cap value is best.
- Switch-on rollout (cluster#15, merged) and rollback rule: remove the label;
  never clear `spec.status` by hand (Kueue cancels such runs).
- k3s/etcd restarts on karnataka (about hourly under load) may ease
  with the cap; unverified.

## Measurement

Baseline and follow-up metrics: timeout share of finished runs
(target <5%), succeeded share, median/p90 duration, concurrent running.
Baseline and after rows are in [../measurement.md](../measurement.md).

**Cluster-side follow-up (24 h to 2026-12-30T15:37:06Z).** Timeout share
0/325 = 0%, succeeded share 319/325 = 98.2%, median/p90 duration not
recorded, peak concurrent running not recorded. The daily reports from
2026-12-25 to 2026-12-30 each show 0% timeouts (printed as whole percents,
so under 0.5%, not proven zero). The <5% target is met in
these samples, against 22% on 2026-12-19. The drop cannot be attributed to
the cap alone, since load, placement and quotas also changed. A run counts as
a timeout only when its reason is `PipelineRunTimeout`, `TaskRunTimeout` or
`Timeout`; repos with no runs in a window are absent; percentages are of
non-cancelled runs. Sources and figures:
[`data/summaries/konflux-cluster-observer-2026-12-30.json`](../../data/summaries/konflux-cluster-observer-2026-12-30.json).

**PaC check-run follow-up.** The after window (2026-12-21..2026-12-27) was
measured on 2026-12-28 from
[run 52355437366](https://github.com/tuna-os/ci/actions/runs/52355437366):
timeout share 0/176 = 0%, succeeded share 175/176 = 99.4%. On its own it does
not show the target is met: the same source reports 0/9 = 0% timeouts for the
before window, and it did not reproduce the 13-22% cluster-side timeout share
of 2026-12-19/20. The before window is a date split (2026-12-21T00:00Z), and
its last ~23 h are after the cluster#15 merge, so it is not a pre-cap
baseline. The data is partial (`partial_reason` "per-repo API share"; PR-run
counts are lower bounds, with 1,255 tuna-desktop and 417 tunaOS PRs unscanned;
PaC check runs, not cluster PipelineRun counts). The figures are saved in
[`data/summaries/pac-checks-measure-2026-12-28.json`](../../data/summaries/pac-checks-measure-2026-12-28.json).
For fuller per-repo numbers, dispatch
[`konflux-measure.yml`](../../.github/workflows/konflux-measure.yml) (it runs
[`scripts/pac-checks-measure.py`](../../scripts/pac-checks-measure.py))
with the `repos` input, one or two repos per run.

Check-run method and limits (full text in
[../measurement.md](../measurement.md#konflux-admission-cap-baseline-2026-12-19-issue-67)):

- The workflow reads GitHub check runs only. It counts PaC runs that
  report to GitHub; hand-made PipelineRuns are excluded.
- It reads default-branch commits, every PR updated since the window
  start with its commits (by committer date), and the heads of PRs updated
  in the window. PR runs are a lower bound. When the per-repo SHA cap
  (default 400) trips, SHAs are cut round-robin over PR heads, PR commits
  and default-branch commits, so PR runs are not dropped first.
- A check with no `completed_at` counts only in the window that contains
  its start (reported as `unfinished_in_progress`). The API cap defaults to
  900 because `github.token` allows 1,000 requests/hour. The calls are
  shared evenly across repos (calls left divided by repos left), so every
  repo is attempted; a repo at its share is flagged `share_exhausted` and
  PR listing stops at a quarter of the share and PR scanning at half. A
  budget hit while listing commits or PRs keeps the pages read so far and
  still reads the SHAs known. A rate-limit error stops the run and lists
  later repos as not attempted; the aggregate then names the repos it
  covers. The `repos` and `time_budget_min` dispatch inputs allow one run
  per repo.
- Concurrency is a proxy from check-run start/end overlap, not the
  cluster's running count. Durations are `completed_at - started_at`.
- A check is a timeout when its conclusion is `timed_out`, or when it is a
  `failure` whose output title or summary uses PaC's PipelineRun timeout
  wording (`PipelineRunTimeout`, `PipelineRun ... timed out`, `... exceeded
  ... timeout`, `... failed to finish within`). A bare "timeout" in a
  failed task's log excerpt does not count, and `success` or `cancelled`
  checks never do.
- Exit codes: 0 complete, 2 partial (report still written), 64 bad
  arguments. The job is green with a warning on 2 when at least one repo
  was read.
- The default `github.token` reads the org's public repos only. The eight
  default repos were public when this was written; an unreadable one makes
  the run partial.
