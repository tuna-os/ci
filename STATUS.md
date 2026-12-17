# Status — 2026-12-17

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
- Post-upgrade survey 2026-12-17 ~13:22 EST: queue draining
  (22 real waiting under 24 h, down from 67 at 12:52), but
  in-progress jobs still below the old 60 cap while work queued —
  concurrency groups / other throttling still to characterize
  (issue #2). The 30-min queue watch also checks the hosted-runners
  page for the limit moving off 180.

## Self-hosted: bihar live, runner-group move pending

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
- **Fix step 2 pending (needs on-host helm, do not skip):** move the
  live scale set into the new group. Run on bihar when no
  `tuna-ci-bihar` jobs are queued/running:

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

  Then dispatch Runner smoke from tuna-os/ci (label
  `tuna-ci-bihar`) and confirm it runs; a repo outside the selected
  five must no longer be able to queue onto the label. If ARC
  refuses the group change in place, delete and recreate the
  AutoscalingRunnerSet from the same values with
  `runnerGroup: tuna-ci-bihar` — values sketch:
  [docs/bihar-runner-values.yaml](docs/bihar-runner-values.yaml).
  Until this runs, the Default-group exposure above is still live.
- Runner image pinned by digest in the values sketch:
  `ghcr.io/actions/actions-runner@sha256:c42d2486c3e48af611257202bf1616cceaa916d5b56d5a1c84a5a138d206e84f`
  (`:latest` resolved via GHCR registry API 2026-12-17). Bump the
  digest deliberately; never float on `:latest`.

## karnataka

- `/var` at **96%** (37 GB free); ARC listeners **Pending under
  DiskPressure**. Gentle cleanup only (James); CI storage belongs on
  scratch, never root. Karnataka scale sets are not usable capacity
  until disk headroom returns.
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
- Measurement collector itself (issue #1); per-slot cache volumes,
  staging registry, zot mirror (docs/local-cache-bihar.md is design).
