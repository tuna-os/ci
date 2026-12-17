# Self-hosted runner plan (summary)

Full plan with baseline data: **hanthor/dotfiles#498**
(`docs/src/cluster/ci-runners.md` + baseline JSON). This doc is the
coordination summary; update the full plan there or migrate it here
by decision in this repo.

## Why

- Hosted pool is **60 concurrent jobs and saturates** (60/60 on
  2026-12-17 12:27 EST; "~21" was active runs, not jobs), queues
  peak ~96 waiting, mostly fresh work — not stale runs. Fair-use
  throttling beyond saturation is a hypothesis to test, not a
  measured fact. Evidence: [evidence.md](evidence.md). Per-job speed on 4-vCPU hosted runners with cold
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
  characterization, and on-host check of the November 2026 ARC
  scale sets recorded in the dotfiles handbook vs zero registered
  runners today (revive vs rebuild). See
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

## Blockers (2026-12-17)

- Muse SSH access to karnataka/bihar pending key install
  (physical-access window week of 2026-12-22).
- karnataka root disk last read 90% — cleanup before runner
  workspaces land; CI storage on scratch, never root.
- ARC GitHub App creation (James) when phase 1 starts.
