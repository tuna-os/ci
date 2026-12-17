# CI best practices from large open-source orgs

Research compiled 2026-12-17. Question from James: how do orgs that
burn enormous GitHub runner capacity — Homebrew, systemd, others —
maximize runners and avoid throttling? Distilled below with sources;
"applies" notes map each practice to tuna-os.

## The throttling reality

- GitHub's own limits doc warns: "You may be rate limited by GitHub
  Actions when you scale your usage," and limits are subject to
  change. Nominal plan concurrency (Team: 60 jobs) is a ceiling, not
  a guarantee of sustained throughput.
  <https://docs.github.com/en/actions/reference/limits>
- tuna-os observation (corrected 2026-12-17): the 60 is concurrent
  **jobs** and it saturates — screenshot 2026-12-17 12:27 EST shows
  All jobs usage 60/60, all Linux, active jobs 29–60+ min old;
  queues to 96 waiting. Muse's "~21" was active *runs* (matrix
  jobs fill the slots). James hypothesizes fair-use throttling on
  top of saturation; that is unproven. Phase-0 measurement must
  separate saturation, any fair-use enforcement, per-repo
  scheduling, and serialization in our own workflows (job-level
  concurrency, not run-level). Evidence: [evidence.md](evidence.md).
- Community reports describe queueing/abuse-review enforcement after
  usage spikes on public repos; standard hosted runners are free and
  unlimited in minutes on public repos, so enforcement shows up as
  queueing, not billing.
  <https://merginit.com/blog/20062026-free-cicd-comparison>

**Applies:** plan around measured job-level saturation and queue
wait, not the nominal 60 alone; treat reducing hosted load
(self-hosting trusted work, cancelling superseded runs) as a way
to buy back headroom for fork PRs that must stay hosted.

## Homebrew: dispatch, don't flood

- Bottle builds are maintainer-dispatched (`dispatch-build-bottle`,
  `dispatch-rebottle`) with a per-formula concurrency group
  (`concurrency: bottle-${{ formula }}`), so rebuilds of the same
  formula serialize instead of duplicating, and heavy work starts
  when a human/bot decides, not on every push.
  <https://github.com/Homebrew/homebrew-core/blob/5474481a5618a9c363d707765b8e34bb37488eed/.github/workflows/dispatch-build-bottle.yml>
- Runner selection is explicit per dispatch: hosted macOS/Linux
  labels or `linux-self-hosted-1`; a prepare job computes the runner
  matrix, build jobs run `brew test-bot`, upload happens in a
  separate cheap hosted job. Heavy and light work are split across
  runner classes deliberately.
  <https://docs.brew.sh/Bottles>
- Automation (autobump, automerge) opens/merges PRs, but the
  expensive build farm work is gated and batched by dispatch.

**Applies:** image/package builds should be dispatchable and
concurrency-grouped per artifact (one build per image at a time,
newest wins), with cheap orchestration on hosted runners and heavy
builds on self-hosted. Hive landing many PRs is our autobump
equivalent — the merge/build side needs the same gating discipline.

## systemd: hosted matrix, cancel aggressively, cache hard

- systemd's mkosi CI runs a large distro/arch matrix on standard
  hosted runners (`ubuntu-24.04`, `ubuntu-24.04-arm`) — no
  self-hosted fleet evident — with per-matrix-cell concurrency
  groups and `cancel-in-progress: true`, so a new push kills the
  superseded matrix instead of queueing behind it.
  <https://github.com/systemd/systemd/blob/main/.github/workflows/mkosi.yml>
- They fight the hosted runner's small disk directly (freeing space,
  btrfs loop image) — a sign hosted limits shape their workflow.
  <https://github.com/systemd/systemd/blob/main/.github/workflows/mkosi.yml>
- Actions are pinned by commit SHA, not floating tags (same file).

**Applies:** cancel-in-progress on every PR-triggered matrix is
table stakes we should verify org-wide. But systemd's workload
(compiles + boot tests) fits hosted runners better than bootc image
builds with huge layer caches; their disk workarounds are what
self-hosting avoids. Pin third-party actions by SHA in shared
workflows.

## Rust: tiered CI + rollups (batching)

- Three build tiers: small PR subset on every push, full "auto"
  suite on the merge commit via bors merge queue, and on-demand
  "try" builds. Main is never broken because the full suite runs
  pre-merge on the exact merge result.
  <https://rustc-dev-guide.rust-lang.org/tests/ci.html>
- Rollups batch many low-risk PRs into one full-suite run;
  risk labels (always/maybe/iffy/never) decide inclusion. With
  ~3-hour CI, rollups are how merge throughput scales.
  <https://forge.rust-lang.org/release/rollups.html>

**Applies:** this is the Hive answer. Fast checks per PR, heavy
suites once in the merge queue, and batch/rollup low-risk Hive PRs
instead of full suites each. GitHub's native merge queue builds
every entry; batching may need queue configuration or a bot —
measure first.

## NixOS: separate PR CI from trusted build farm

- OfBorg builds/tests PRs and reports to GitHub; Hydra builds the
  official cache on trusted hardware only. Untrusted PR code never
  touches the signing/cache infrastructure.
  <https://blog.erethon.com/blog/2025/07/31/how-nixos-is-built/>
- Their GitHub Actions usage is lint/eval only (~$14.5k/mo covered
  by GitHub in Jul 2025); package building lives on their own farm
  (Hetzner dedicated), and staging branches consolidate
  large-rebuild changes to avoid farm churn.
  <https://discourse.nixos.org/t/transforming-global-software-distribution-with-nixpkgs/64989/19>

**Applies:** exactly our security line, at larger scale — hosted/
untrusted tier vs trusted self-hosted tier, with consolidation
branches for churn-heavy changes. Also validates Hetzner dedicated
as the default rented build-farm hardware.

## ARC / self-hosted fleet practice

- Ephemeral runners only: one job per fresh pod/VM, JIT
  registration, scale sets with min/max bounds, separate namespaces
  and runner groups per trust tier, no service-account token, no
  privileged/dockerd, egress allowlists.
  <http://dev.to/florient_4262fab5463a691/hardening-self-hosted-ci-runners-isolation-ephemerality-and-token-theft-in-pipelines-11in>
- GitHub's guidance: self-hosted runners should almost never serve
  public-repo fork PRs; autoscaling must be ephemeral. Authenticate
  ARC with a GitHub App, not a PAT. Pin runner images by digest.
  <https://angri-tech.org/en/blog/self-hosted-github-actions-runners-on-kubernetes-with-arc>
- Right-size tiers (small/medium/large labels) instead of one
  runner size; most jobs aren't CPU-bound.
  <https://github.com/robotijn/ctoc/blob/HEAD/skills/infrastructure/ci-runner-setup/SKILL.md>

**Applies:** karnataka k3s + ARC scale sets per trust tier is the
standard shape; our phase plan already matches. Add: egress policy,
digest pinning, GitHub App auth from day one.

## Demand cuts that always pay

- `concurrency` + `cancel-in-progress` on PR workflows (not on
  deploys/main); path filters; don't pair unfiltered `push` with
  `pull_request` (double runs); heavy suite in merge queue only.
  <https://www.qovery.com/blog/speed-up-github-actions-ai-coding-agents>
- Actions cache is 10 GB/repo by default with 7-day eviction —
  image layer caches blow through it; use registry cache
  (BuildKit `type=registry`) or local disk on self-hosted.
  <https://infraforge.agency/problems/github-actions-slow/>
- Org Insights → Actions Performance Metrics gives queue/run time
  per workflow for up to 100 days with CSV export — free phase-0
  data source.
  <https://docs.github.com/en/organizations/collaborating-with-groups-in-organizations/viewing-insights-for-your-organization>

## Not applicable / caution

- Larger GitHub-hosted runners: paid even on public repos
  (<https://docs.github.com/en/actions/reference/runners/larger-runners>),
  and we currently have zero hosted-runner configurations
  (API check 2026-12-17, see [evidence.md](evidence.md)). Could suit a
  few heavy trusted jobs, but per-minute pricing loses to owned
  hardware at our volume; revisit only with measurement.
- Kubernetes Prow/TestGrid-scale infra: overkill for one org on
  GitHub Actions; ARC + merge queue covers it.
- Persistent (non-ephemeral) self-hosted runners: explicitly
  against current guidance; the old November ARC setup on
  karnataka must be checked for this before any revive.
