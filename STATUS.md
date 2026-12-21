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
  Throttling is still unproven: the earlier per-job sample (ci-measure
  run 50613738369) showed max wait 61 min and missed the burst; Support
  ticket #5167528 is pending. The first narrow 2026-12-19 run
  (50686178430) hit the 1,000-run API cap for installer; hourly slicing
  and `truncated_days` were added to `measure.py`. The hourly-sliced
  rerun (50710909357) sampled all four requested repos without
  truncation (installer 1,099 runs / 3,379 jobs; tunaOS 724 / 5,545;
  tuna-desktop 240 / 4,090; tunaos-packages 521 / 3,228). These
  completed-job maxima cannot measure the oldest live queued jobs, so
  the measurement gate remains open, so issue #2 is still open. The
  collector retains `peak_queued` in append-only measurement JSONL as
  well as summary output. The two-day per-job remeasurement
  (ci-measure run 50781791869, 2026-12-18..19 UTC) is recorded in
  docs/measurement.md: the requested `summaries/2026-12-21.json` was
  absent from the fetched data branch, so only installer figures from
  the maintainer's ruling are recorded (1,355 runs, 4,320 jobs,
  wait p50/p90/max 4.2/64.5/154.8 min, no truncated days). Other repo
  figures and the hourly concurrency series are unavailable; therefore
  per-job data still does not establish waits while running jobs stayed
  below 180. The run's public metadata confirms it uploaded artifact
  `ci-measure` (ID 17432992427) and skipped the append step, consistent
  with a partial measurement (inferred, not verified); its archive
  requires authentication (HTTP 401 here), so
  exact `partial_reason`, `read_errors`, other repo rows, and concurrency
  values remain pending rather than inferred. The installer figures are
  recorded in docs/measurement.md. Per-job evidence still does not show
  whether jobs waited while running stayed below 180; throttling remains
  unproven and Support ticket #5167528 remains pending.
  The 30-min queue watch also checks the hosted-runners page for
  the limit moving off 180.

## Self-hosted: bihar live, runner group fixed

Architecture decision (2026-12-20, issue #7):
[docs/decisions/0001-build-farm.md](docs/decisions/0001-build-farm.md).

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
