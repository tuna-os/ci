# Self-hosted runner plan (summary)

> Current status: [../STATUS.md](../STATUS.md) (dated; supersedes
> stale figures in this dated research doc).

Full plan with baseline data: **hanthor/dotfiles#498**
(`docs/src/cluster/ci-runners.md` + baseline JSON). This doc is the
coordination summary; update the full plan there or migrate it here
by decision in this repo.

## Why

- Hosted pool was **60 concurrent jobs and saturated** (60/60 on
  2026-12-17 12:27 EST; "~21" was active runs, not jobs), queues
  peak ~96 waiting, mostly fresh work — not stale runs. Fair-use
  throttling beyond saturation is a hypothesis to test, not a
  measured fact. Evidence: [evidence.md](evidence.md). Superseded
  later 2026-12-17: Enterprise upgrade raised the limit to 180 and
  bihar ARC went live — current state in [../STATUS.md](../STATUS.md). Per-job speed on 4-vCPU hosted runners with cold
  cache and 14 GB disk is the other half of the pain
  (tuna-desktop `ci` median 45 min, p90 128 min).
- Owned hardware: karnataka 32c/128 GB + bihar 24t/64 GB
  (relocating to a good link week of 2026-12-22). One such box
  outperforms the hosted pool on wall-clock for heavy trusted jobs
  (warm cache, NVMe, KVM, all threads usable by one job).
- Pricing: [pricing.md](pricing.md). Owned first; Hetzner/OVH if
  buying; AWS credits (application pending) for burst/experiments.

## Phases

- **Phase 0 — measure.** Per-job queue wait + runner-minutes
  instrumentation, ≥7-day baseline, saturation/fair-use
  characterization. (The November 2026 ARC scale sets were revived
  rather than rebuilt: bihar is live, karnataka is DiskPressure-
  blocked — see [../STATUS.md](../STATUS.md).) See
  [measurement.md](measurement.md).
- **Phase 1 — trusted-only on karnataka.** ARC ephemeral scale
  sets, resource quotas so CI doesn't crowd James's work, Hives, or
  Konflux; kill switch; hosted fallback via label variable.
  Trusted = push to main, merge queue, internal branches,
  schedules. Fork PRs stay hosted.
- **Phase 2 — image builds + demand cuts.** Move heavy image/
  package builds self-hosted; concurrency/cancel-in-progress and
  path-filter audit org-wide; heavy suites merge-queue-only;
  rollup/batching for low-risk Hive PRs.
- **Phase 3 — fork PRs, only with VM isolation.** Throwaway-VM
  runners (fresh VM per job) before any untrusted code touches
  self-hosted capacity. Optional; hosted may remain right for forks.
- **Phase 4 — bihar as full second host.** After relocation and
  link re-measurement; lift compute-only restriction, add scale
  sets, re-balance.

Each phase has a measurement gate: queue wait, runner-minutes, and
wall time before/after, recorded in this repo.

## Security line (non-negotiable)

Fork-PR code never runs on karnataka containers. Ephemeral runners
only, separate trust tiers/namespaces/runner groups, GitHub App
auth for ARC, pinned runner images, egress allowlists, no secrets
beyond job scope. Rationale and peer evidence:
[best-practices.md](best-practices.md).

## Blockers (2026-12-17; current state in [../STATUS.md](../STATUS.md))

- Bihar scale set still in the Default runner group until the
  on-host helm move into the selected-repos `tuna-ci-bihar` group
  (id 10) runs — exact command in STATUS.md.
- karnataka /var 96%, ARC listeners Pending under DiskPressure —
  gentle cleanup only; CI storage on scratch, never root.
- (Resolved 2026-12-17: Muse SSH key installed on karnataka and
  bihar; access is no longer pending.)
