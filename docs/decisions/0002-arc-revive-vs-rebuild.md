# 0002 — ARC on karnataka and bihar: revive, not rebuild

- **Status:** accepted, 2026-12-20
- **Issue:** [#3](https://github.com/tuna-os/ci/issues/3)
  (stays open for the karnataka disk gate; follow-up
  [#93](https://github.com/tuna-os/ci/issues/93))
- **Made by:** hive-lite's decider, on the maintainer's behalf.
- **Reversibility:** reversible by a later numbered record in this
  directory.
- **Context:** [../runner-plan.md](../runner-plan.md),
  [../best-practices.md](../best-practices.md), current state in
  [../../STATUS.md](../../STATUS.md). Builds on
  [0001-build-farm.md](0001-build-farm.md).

## Findings (2026-12-17; for today see STATUS.md)

- **karnataka:** `/var` at 96%, scratch at 83%, ARC listeners
  Pending under DiskPressure. Scale sets `tuna-ci-24.04`,
  `tuna-ci-26.04` and `tuna-iso-gpu` still exist. Runner group
  `tuna-desktop-karnataka` is selected correctly.
- **bihar:** live, 1.7 TB free, scale set in the `tuna-ci-bihar`
  group.
- Zero registered runners on karnataka is expected for ephemeral
  scale sets that cannot schedule: the cause is disk, not ARC.

## Decision

**REVIVE** the existing scale sets; do not rebuild.

- bihar is already live on that basis.
- A karnataka rebuild is not needed: its problem is disk, and a
  rebuild would not change that.

## Constraints on revival

- Unprivileged kubernetes container mode only.
- Ephemeral runners only.
- GitHub App auth.
- Runner images pinned by digest, per
  [best-practices.md](../best-practices.md).
- Trusted-tier work only; no fork-PR code on karnataka.

## Karnataka gate

Karnataka revival waits on all three:

1. James's disk-reclaim decision.
2. Scratch below 70%.
3. The [#1](https://github.com/tuna-os/ci/issues/1) baseline
   running.

Quotas must protect James's work, Hives and Konflux (core cap in
0001 §2).

## Phase 1

Phase 1 is trusted-only on bihar and is already underway. See
[runner-plan.md](../runner-plan.md) and
[STATUS.md](../../STATUS.md); not duplicated here.
