# 0001 — Build farm architecture

- **Status:** accepted, 2026-12-20
- **Issue:** [#7](https://github.com/tuna-os/ci/issues/7)
- **Made by:** hive-lite's decider, on the maintainer's behalf, under
  the maintainer's instruction to make all human decisions.
- **Reversibility:** every decision below is reversible by a later
  numbered record in this directory.
- **Research:** [../build-farm.md](../build-farm.md) (options,
  phases). Current state: [../../STATUS.md](../../STATUS.md).

## Decisions

### 1. Architecture: option A

GitHub Actions stays the front door.

- Fork PRs and light checks stay on GitHub-hosted runners.
- Trusted heavy work goes to ARC ephemeral scale sets. Trusted means
  push to main, `merge_group`, schedules and dispatch. Fork PRs never
  run there.
- **bihar first.** Privileged dind is allowed there only.
- **karnataka later**, in unprivileged kubernetes container mode only.
- Konflux stays narrow: prove-or-kill for release artifacts only
  (Phase 4).
- Native merge queue on the busiest repos.
- Buildkite, Woodpecker, Zuul and Prow are rejected for now. The
  revisit triggers are the ones already in
  [build-farm.md](../build-farm.md).

### 2. karnataka core cap

CI scale sets combined get at most **16 of 32 cores and 64 of
128 GB**. Enforce it as `maxRunners` × per-runner CPU/memory limits.
The cap applies only once Phase 3 entry conditions hold: `/var`
reclaimed and scratch below 70%.

### 3. arm64 route

GitHub-hosted arm64 runners (`ubuntu-24.04-arm`), on demand, per
workflow. No self-hosted arm64 hardware. Testing Farm aarch64 stays
the Phase 4 eligibility check. arm64 does not drive the farm choice.

### 4. SLSA requirement

SLSA Build **L2** for release artifacts, via GitHub artifact
attestations plus cosign signing in the release workflows. L3 is not
required. Konflux L3 output is evaluated only in the Phase 4
prove-or-kill.

### 5. Phase 0 baseline

Issue [#1](https://github.com/tuna-os/ci/issues/1) and the
[measurement.md](../measurement.md) baseline (2026-12-10 to
2026-12-17) are the "before" for every migration claim.

### 6. Phase 1 scope

Pick by slot-minutes from the measurement.md baseline, limited to
repos already in the `tuna-ci-bihar` runner group (STATUS.md).

- **First:** tuna-mail (~7,091 min/wk; start with Build - Android)
  and the tunaOS image builds. Push-to-main only, via a `runs-on`
  label with a hosted fallback variable.
- **Next candidates:** tuna-desktop (~16,147) and tunaos-packages
  (~9,331). The operator must add them to the runner group first.
- **Gate:** 7-day before/after of queue wait, wall time and hosted
  slot-minutes for the migrated jobs, recorded in
  [measurement.md](../measurement.md).

### 7. Security line checklist

| Requirement | Where the design meets it | Status |
|---|---|---|
| No fork-PR code on self-hosted runners | Workflow policy: self-hosted only for main, merge queue, schedules, dispatch ([STATUS.md](../../STATUS.md), self-hosted section) | Enforced by review |
| No privileged pods on karnataka | karnataka is unprivileged kubernetes mode only ([runner-plan.md](../runner-plan.md), [build-farm.md](../build-farm.md) Phase 3) | Design met; karnataka not yet usable |
| Ephemeral runners only | ARC scale sets register runners per job only ([STATUS.md](../../STATUS.md)) | Met |
| Runner group restricted to selected repos | Group `tuna-ci-bihar` (id 10), 5 repos ([STATUS.md](../../STATUS.md)) | Met |
| A repo outside the selected five cannot queue onto the label | Listed as remaining verification in [STATUS.md](../../STATUS.md) | **Pending operator verification** |
