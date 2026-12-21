# Status — 2026-12-21

Single dated source of current state for this repo. README and docs
link here; dated research docs keep their original figures as
historical snapshots and are superseded by this file where they
conflict. Update this file (and its date) instead of scattering
status across docs.

## Hosted runners

- tuna-os upgraded Team → **GitHub Enterprise** 2026-12-17 (1 seat,
  $21/mo + tax after a $9.87 prorated charge).
- Hosted concurrency limit now shows **180 concurrent jobs** on the
  hosted-runners settings page — triple the old Team 60 cap, but not
  the 500 GitHub documents for Enterprise.
- Support ticket **#5167528** submitted 2026-12-17 (180 vs documented
  500, fair-use throttling check, OSS sponsorship/discount/credits);
  reply pending. Draft text: docs/enterprise-perks-for-ci.md.
- Post-upgrade surveys 2026-12-17: queue draining (67 real
  waiting 12:52 EST → 15, then 10 at 15:22), oldest real wait
  6.9 h (protected image installer). Running jobs crossed the old
  ceiling the same afternoon: **71 jobs ~13:55 EST, then 113 API
  jobs across 45 active runs at 15:22 EST — first count over
  100**, using the 180 headroom. The 2026-12-17 "hard-60-ceiling /
  fair-use-throttling refuted" verdict was **superseded**: issue #2
  was **reopened 2026-12-19** after an overnight collapse (running
  jobs <=57 while 675-1,044 jobs queued, after 136 proven 2026-12-18).
  Throttling/starvation is again the leading, unproven hypothesis;
  characterization in [docs/measurement.md](docs/measurement.md#hosted-pool-collapse-2026-12-19-issue-2).
  Update 2026-12-20: top-8 serialization audit done offline
  (docs/measurement.md; no group/max-parallel/merge_group explains
  the collapse) and hosted-load recommendation sized (estimate: ~79 of
  136 concurrent jobs must leave hosted or never start; bihar's 4
  runners cannot absorb it, so flood-size cuts matter more).
  The two-day per-job remeasurement (run 50781791869) was partial and
  its artifact was not readable here; its installer figures are recorded
  in docs/measurement.md. The public 2026-12-20 summary (generated
  2026-12-20 20:38 UTC, fan-out cap 40 runs/day/repo across 8 default
  repos; lower bound) sampled a peak of 98 jobs and 1,078 queued jobs
  against the 180 cap. At 2026-12-18 21:00-23:00 UTC, the sampled
  running peak was 56-89 with 634-670 jobs queued per hour. Zero sample
  rows at 02:00-08:00 UTC on 2026-12-19 may reflect the fan-out cap and
  do not show the pool was idle. Saturation at the old Team cap of 60
  explained pre-upgrade queues; the serialization audit does not explain
  the 2026-12-19 collapse. The per-job waits with headroom below 180 are
  consistent with GitHub-side throttling but do not prove it.
  Confirmation is the response to Support ticket #5167528, tracked in
  issue #11; the response is pending. Issue #2 remains open pending the
  support answer (#11) and measured mitigation result (#109).
  Whether a higher limit is requestable is unknown, and no measurement
  yet shows that moving trusted work or canceling superseded PR work
  restores hosted headroom for fork PRs. The load-reduction proposal
  is an estimate, not a measured mitigation.
  The 30-min queue watch also checks the hosted-runners page for
  the limit moving off 180.

## Self-hosted: bihar live, runner group fixed

Architecture decision (2026-12-20, issue #7):
[docs/decisions/0001-build-farm.md](docs/decisions/0001-build-farm.md).

- **2026-12-21: `tuna-ci-bihar` cannot start runners.** Since bihar
  joined karnataka's cluster, the `tuna-ci-runner-pods` admission
  policy refuses its pods. Fix, waiting to be applied:
  [tuna-os/cluster#80](https://github.com/tuna-os/cluster/pull/80).
  The entries below describe the state before that.
- Bihar ARC scale set **`tuna-ci-bihar` is live**: max 4 ephemeral
  dind runners, smoke job passed, ~1.7 TB free. Separate clusters
  per host (bihar/karnataka not merged); ARC on both is the
  direction. Ephemeral scale sets register runners only for jobs, so
  an empty org runners list at idle is expected, not "zero runners".
- **Exposure confirmed 2026-12-17:** the scale set sits in the
  **Default** runner group (visibility: all repositories,
  public repositories allowed) — any repo in the org could target
  the `tuna-ci-bihar` label.
- **Fix step 1 done 2026-12-17:** runner group **`tuna-ci-bihar`
  (id 10)** created via API, visibility `selected`,
  `allows_public_repositories: true` (the selected repos are
  public), restricted to exactly: `tuna-os/tunaOS`, `tuna-os/ci`,
  `tuna-os/tuna-mail`, `tuna-os/escape-hatch`, `tuna-os/spindle`.
  Verified via `GET /orgs/tuna-os/actions/runner-groups/10/repositories`
  (5 repos). Not restricted to specific workflows: GitHub's
  workflow restriction is per workflow path, which would break the
  selected repos' own workflows; branch/event trust (main, merge
  queue, schedules, dispatch — never fork PRs) stays a workflow
  policy, enforced by review until VM-isolated runners exist.
- **Fix step 2 done 2026-12-17:** on-host `helm upgrade` with
  `runnerGroup=tuna-ci-bihar` executed on bihar; Runner smoke
  run 50151814975 (tuna-os/ci, label `tuna-ci-bihar`) completed
  **success**, verifying the selected-repos group serves jobs.
  Default-group exposure closed. Command used (for reference):

  ```sh
  helm list -A | grep -i tuna-ci        # confirm release name + namespace
  helm upgrade tuna-ci-bihar \
    oci://ghcr.io/actions/actions-runner-controller-charts/gha-runner-scale-set \
    --namespace <namespace-from-helm-list> \
    --reuse-values \
    --set runnerGroup=tuna-ci-bihar
  kubectl -n <namespace> get autoscalingrunnerset -o yaml | grep -i -A2 runnerGroup
  gh api orgs/tuna-os/actions/runner-groups/10/runners   # scale set runners appear here when jobs run
  ```

  Values sketch:
  [docs/bihar-runner-values.yaml](docs/bihar-runner-values.yaml).
  Remaining verification: a repo outside the selected five must
  no longer be able to queue onto the label.
- Runner image pinned by digest in the values sketch:
  `ghcr.io/actions/actions-runner@sha256:c42d2486c3e48af611257202bf1616cceaa916d5b56d5a1c84a5a138d206e84f`
  (`:latest` resolved via GHCR registry API 2026-12-17). Bump the
  digest deliberately; never float on `:latest`.

## karnataka

- Manifests for reviving the scale sets are staged in
  [runners/karnataka/](runners/karnataka/README.md), waiting on the
  disk gate (#93).
- `/var` at **96%** (37 GB free), scratch
  `/var/lib/tuna-ci-scratch` **83%** (160 GB free, 2026-12-17);
  ARC listeners **Pending under DiskPressure**. Gentle cleanup
  only (James); aggressive disk reclaim is his decision. CI
  storage belongs on scratch, never root. Karnataka scale sets
  are not usable capacity until disk headroom returns — bihar
  first, karnataka later (phasing inverted 2026-12-17, issue
  #16).
- SSH access is **no longer pending**: James added Muse's key to
  both karnataka and bihar 2026-12-17 and approved experimenting
  with both. (Older docs saying "access pending" are superseded.)

## Measurement data

Raw per-job JSONL is **not** committed (`.gitignore`: `*.jsonl`,
`data/raw/`): it lives on the collector host / as workflow
artifacts. Only aggregated summaries are committed, under
`data/summaries/`. See docs/measurement.md.

## Deferred (issue #15, not done here)

- Public/private split of this repo's host/billing detail — James's
  decision.
- Reusable tag-and-release workflow with GitHub App token.
- Watchdog that opens an issue when a scheduled job fails/doesn't run.
- tuna-desktop VM boot test as required merge-queue check on the
  trusted self-hosted lane.
- Per-slot cache volumes, staging registry, zot mirror
  (docs/local-cache-bihar.md is design). Measurement collector
  shipped 2026-12-17: `scripts/measure.py`, first summary
  `data/summaries/2026-12-17.json` (issue #1).
