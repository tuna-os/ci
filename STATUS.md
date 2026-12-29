# Status — 2026-12-22

Single dated source of current state for this repo. README and docs
link here; dated research docs keep their original figures as
historical snapshots and are superseded by this file where they
conflict. Update this file (and its date) instead of scattering
status across docs. Readings are from 2026-12-22 04:00–04:30 UTC
unless a line says otherwise.

Why each kind of work runs where it does:
[decision 0007](docs/decisions/0007-runner-groups.md) (three runner groups, with
test results), which builds on
[decision 0005](docs/decisions/0005-where-jobs-run.md).

## GitHub-hosted runners

- Plan: **GitHub Enterprise** since 2026-12-17 (1 seat). The settings page
  shows a limit of **180 concurrent jobs**; GitHub documents 500. Support
  ticket **#5167528** asks about the difference; no answer yet (#11).
- GitHub does not give us those 180. Samples on 2026-12-22 showed about 47 of
  our jobs running while 165–270 waited. The cause is unproven; the
  history and the 2026-12-19 collapse are in
  [measurement.md](docs/measurement.md#hosted-pool-collapse-2026-12-19-issue-2).
- Until the limit moves, sending GitHub fewer and shorter jobs is what helps.
- Before/after hosted-headroom result (2026-12-19 vs 2026-12-22..27):
  [measurement.md, issue #109](docs/measurement.md#hosted-headroom-measurement-issue-109-beforeafter).
  The Support ticket answer is still tracked in #11.

## AWS runners (RunsOn)

- **Live since 2026-12-22** in us-east-2: up to 8 spot machines of 16 vCPU.
  Guide: [runs-on-aws.md](docs/runs-on-aws.md). Rollout, one wave at a time:
  [decision 0004](docs/decisions/0004-runs-on-rollout.md).
- **Wave 1, Package Factory:** four chains are building on AWS. Runs and the
  hosted figures to compare with:
  [measurement.md](docs/measurement.md#runson-trial-2026-12-22). No result yet.
- `PACKAGE_FACTORY_RUNNER` in tunaos-packages is `runs-on`, so the weekly
  schedule (Sunday 03:00 UTC) also uses AWS. Delete the variable to go back to
  hosted runners.
- **VM tests:** `VM_TEST_RUNNER` in tunaOS is `runs-on` since 12:24 UTC, so the
  nightly and push Image installer tests use AWS. Expect about $12 a night.
- **BuildStream:** `BST_RUNNER` is `runs-on` in tromso (whole image) and brussels
  (final image), about $0.20 a night each
  ([results](docs/decisions/0007-runner-groups.md#results-on-2026-12-22)).
- **Not on AWS:** Utah packages
  ([decision 0008](docs/decisions/0008-konflux-overflow-on-aws.md)).
- **Credit limit:** a guard on karnataka counts spend every 10 minutes, turns
  the AWS switches off at 85% of the credits and warns if they will not last
  until 2027-06-22, or if the month is heading over its $1,300 budget. A
  second stop inside AWS forbids new machines at 90%
  ([decision 0009](docs/decisions/0009-credit-limit.md)).
- A new dispatch of a chain on `main` cancels the run of that chain in progress.
- Fork pull requests never run on AWS.

## Home cluster

One k3s cluster since 2026-12-19: **karnataka** (server, 32 threads) and
**bihar** (agent, 24 threads, slow link). It is described and changed in
[tuna-os/cluster](https://github.com/tuna-os/cluster), not here.

**Pull request checks (Pipelines-as-Code) and Konflux.** Kueue admits runs
against caps per repository and per node. Current caps, with the measurement
behind each: `infrastructure/tekton-kueue/queues.yaml` in tuna-os/cluster.

**Konflux, utah-packages.** A change under `.tekton/`, `tools/` or `config/`
rebuilds all 399 packages without a cache. The rebuild of `0a7d3facd` had 52
succeeded, 2 failed, 16 running and 305 waiting at 04:28 UTC.

**ARC runners.** All four listeners run and were idle:

| Scale set | Max runners | Runner group |
|---|---|---|
| `tuna-ci-24.04` | 2 | `tuna-desktop-karnataka` (9): installer, iso-builder, tuna-desktop, tunaOS |
| `tuna-ci-26.04` | 2 | same |
| `tuna-iso-gpu` | 1 | same |
| `tuna-ci-bihar` | 4 | `tuna-ci-bihar` (10): ci, escape-hatch, spindle, tuna-mail, tunaOS |

- Trusted work only (main, merge queue, schedules, dispatch). The runner groups
  limit repositories, not events, so workflows must keep fork PRs out.
- An empty org runner list at idle is normal: ephemeral scale sets register a
  runner only for a job.
- tuna-desktop has `CI_RUNNERS=hosted`: its jobs do not use these sets.

**karnataka's disks.** Root (`/var`) 88% used, 105 GB free; scratch
(`/var/lib/tuna-ci-scratch`) 42% used, 537 GB free. The DiskPressure of
2026-12-17 is gone. `/var` stays the tight one: it fell to 74 GB free at
03:57 UTC while Rust builds filled a shared cache, and a timer on the host now
trims that cache. CI storage belongs on scratch, never on root. Whether #93
(revive the karnataka runners) can close is the disk owner's decision.

## Known problems

- **Org settings drift check runs only its per-repo part:** the secret
  `ORG_DRIFT_TOKEN` is not set (tuna-os/ci#185). The run is green with a
  `::warning::`. The per-repo ruleset report read all five configured repos on
  2026-12-27 (values in docs/org-settings.md section 3). The org-level checks
  (runner groups, token permissions, fork-PR approval, org rulesets) are still
  skipped until the token exists, so a green run does not mean org settings
  were verified. A person has to create the token; the workflow header says
  how.
- **A check can stay "queued"** on GitHub although its PipelineRun finished,
  when k3s restarts during the run. Push a new commit to rerun it.
- Fork pull requests need approval for every outside contributor in tromso,
  tunaos-packages, tunaOS and tuna-desktop. ci, cluster, installer and hive-lite
  still use the weaker "first-time contributors" setting.

## Measurement data

Raw per-job JSONL is **not** committed (`.gitignore`: `*.jsonl`,
`data/raw/`): it lives on the collector host / as workflow
artifacts. Only aggregated summaries are committed, under
`data/summaries/`. See [docs/measurement.md](docs/measurement.md).

## Deferred (issue #15, not done here)

- Public/private split of this repo's host/billing detail — James's
  decision.
- Reusable tag-and-release workflow with GitHub App token.
- Watchdog that opens an issue when a scheduled job fails/doesn't run.
- tuna-desktop VM boot test as required merge-queue check on the
  trusted self-hosted lane.
- Staging registry and per-slot cache volumes
  (docs/local-cache-bihar.md is design). The zot pull-through mirror
  runs on bihar, from tuna-os/cluster `infrastructure/registry-cache`.
