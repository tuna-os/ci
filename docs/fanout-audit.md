# Job fan-out audit (issue #6)

Dated 2026-12-20. Docs-only slice of tuna-os/ci#6. Strategy and rules:
[job-fanout.md](job-fanout.md). Current status: [../STATUS.md](../STATUS.md).

Numbers in the original audit below are **quoted from files in this repo**
and were **not re-measured here**. The dated slot-budget results are from
the linked GitHub Actions run. Blank or "gap" cells mean no figure is
recorded; nothing is estimated to fill them. The hosted cap is now 180
concurrent jobs (STATUS.md; it was 60 when the issue was filed).

## Methodology

- Sources: [self-hosted-bang-for-buck.md](self-hosted-bang-for-buck.md)
  (gh API sample, 2026-12-17, recent completed runs; "What the data
  says" table), [measurement.md](measurement.md) (baseline 2026-12-10..17;
  per-job baseline; serialization audit 2026-12-20),
  [sharding-candidates.md](sharding-candidates.md) (ci#25 scan,
  2026-12-18), [evidence.md](evidence.md), and the maintainer's
  2026-12-17 comment on #6 (tuna-desktop `ci` 37 jobs/run, 15-22
  job-min, ~70m median wall; installer 144-149m wall, 32-44 job-min).
- Derived column **avg slots** = job-min / wall-min for the same row.
  It is arithmetic on the quoted ranges, so a range, not a measurement.
  Low avg slots with long wall means the run is waiting or serial, not
  using slots.
- **Setup fraction** = job start to first workflow step / job duration.
  `scripts/slot-budget.py` now records the first real step, its start
  delay, duration, and per-job fraction in `--dump-jobs` JSONL, and reports
  p50 setup timing by workflow. GitHub's generated `Set up job`,
  `Complete job`, and `Post ...` steps are excluded.
- Per-repo jobs/run median and p90, plus the available per-workflow results,
  from the 2026-12-21 slot-budget run are recorded below. The gtk-office-suite,
  spindle, and tunaos-packages figures in the audit table are repo aggregates,
  not workflow-level results. Every repo was capped at its latest 200 runs,
  so these figures are partial.
- In the workflow audit, `path_filterable=True` means the workflow already
  declares `paths` or `paths-ignore` under `on:`; it does not mean a filter
  is recommended or that the current filter covers every relevant file.

Commands to fill the remaining data gaps (read-only, need `gh`):

```sh
scripts/measure.py --repos tuna-desktop,installer,tunaOS,spindle,escape-hatch,gtk-office-suite,tunaos-packages,Tavern --days 7 --out measure-summary.json
scripts/slot-budget.py --org tuna-os --days 7 --max-runs-per-repo 300 --budget-minutes 70 --out-md slot-budget.md --out-json slot-budget.json --dump-jobs slot-budget-jobs.jsonl   # jobs/run p50/p90 and setup timing
scripts/workflow-audit.py --repos tuna-desktop,installer,tunaOS,spindle,escape-hatch,gtk-office-suite,tunaos-packages,Tavern --main-cancel   # matrix size, max-parallel, fail-fast, path filters
scripts/workflow-audit.py --dir CHECKOUT --main-cancel                       # offline, one checkout
```

The timing fixture is checked offline with
`python3 -m pytest tests/test_slot_budget.py -q`; the workflow-audit fixture
is checked with `python3 -m pytest tests/test_workflow_audit.py -q`.
`ci-measure.yml` already runs `measure.py` weekly.

## Audit table (2026-12-20)

| Workflow | Event | Wall | Jobs/run (sample) | Job-min/run | Max job | Avg slots | Setup fraction | Red flags (job-fanout.md) | Source |
|---|---|---|---|---|---|---|---|---|---|
| tuna-desktop `ci` | PR | ~70m median (7-day: median 45m, p90 128m) | 37 | 15-22 | 15m | ~0.2-0.3 | gap | jobs/run >20; mean job under 1 min (15-22 min over 37 jobs), so mostly micro-jobs | bang-for-buck; measurement.md baseline; #6 comment |
| installer E2E/Flatpak | PR | 144-149m | 12-16 | 32-44 | 7-9m | ~0.2-0.3 | gap | median-size job <10m; wall is "mostly queue wait" | bang-for-buck; #6 comment |
| tunaOS Build Icefish | PR | 53-89m | 16 | 308-338 | 43-48m | ~3.5-6.4 | gap | none: real builds, build-bound | bang-for-buck |
| escape-hatch E2E Migration | schedule | 63m | 24 | 690 | 60m | ~11 | gap | jobs/run >20; VM tests | bang-for-buck |
| escape-hatch E2E nightly | dispatch | 61m median | 2 | 50-96 | 45-87m | ~0.8-1.6 | gap | none (single long job) | bang-for-buck; sharding-candidates.md |
| tuna-mail Build-Android | push/PR | 64-122m | 8 | 78-144 | 15-32m | ~0.6-2.3 | gap | none | bang-for-buck |
| gtk-office-suite | PR | 6-13m median | repo aggregate: median 3 / p90 11 (2026-12-21, partial) | gap | gap | gap | gap | "small; fan-out issue" (unquantified) | bang-for-buck; slot-budget run 50813059982 |
| spindle CI / compliance | PR | 18-21m median | repo aggregate: median 2 / p90 16 (2026-12-21, partial) | gap (compliance: 143 job-min/day) | gap | gap | gap | none recorded | bang-for-buck; measurement.md (#29); slot-budget run 50813059982 |
| tunaos-packages Package Factory | schedule | ~633m | repo aggregate: median 3 / p90 12 (2026-12-21, partial) | gap | gap | gap | gap | none recorded; already parallel | bang-for-buck; sharding-candidates.md; slot-budget run 50813059982 |
| Tavern | - | gap | gap | gap | gap | gap | gap | no per-workflow data in repo (repo total ~630 wall-min/week) | measurement.md baseline |
| escape-hatch PR | PR | gap | workflow: median 47.0 / p90 49 (2026-12-21, partial) | gap | gap | gap | gap | gap | slot-budget run 50813059982 |

## Slot-budget results 2026-12-21 (run 50813059982)

Source: [successful slot-budget.yml run 50813059982](https://github.com/tuna-os/ci/actions/runs/50813059982).
Each repo was capped at its latest 200 runs; all repo-level figures below
are partial. Per-workflow results are drawn from those same capped repo
samples.

| Repository | Runs | Jobs | Jobs/run median | Jobs/run p90 | Hosted runner-min |
|---|---:|---:|---:|---:|---:|
| escape-hatch | 200 | 2200 | 1.0 | 47 | 2521.9 |
| gtk-office-suite | 200 | 921 | 3.0 | 11 | 4191.3 |
| installer | 200 | 971 | 3.0 | 12 | 1269.3 |
| spindle | 200 | 1256 | 2.0 | 16 | 3966.5 |
| tuna-desktop | 200 | 4152 | 2.0 | 50 | 18343.4 |
| tuna-mail | 200 | 432 | 1.0 | 6 | 2646.7 |
| tunaOS | 200 | 2988 | 2.0 | 16 | 8351.6 |
| tunaos-packages | 200 | 1899 | 3.0 | 12 | 3391.7 |

| Workflow | Runs | Jobs | Jobs/run median | Jobs/run p90 | Hosted runner-min |
|---|---:|---:|---:|---:|---:|
| escape-hatch/PR | 40 | 1821 | 47.0 | 49 | 1008.3 |
| escape-hatch/E2E Migration Tests | 1 | 24 | 24 | 24 | 522.1 |
| escape-hatch/E2E nightly | 1 | 2 | 2 | 2 | 57.4 |
| escape-hatch/CI | 10 | 102 | 10.0 | 10 | 113.1 |

Org-wide hosted concurrency: cap 180; peak 179 at
`2026-12-21T03:49:15Z`; time-weighted p95 84.

The run's setup-timing output has not yet been copied here, so the setup
fraction cells remain gaps. Tavern was not included in this run.

Repo-level context (wall-min/week, baseline 2026-12-10..17, run wall
time, not job-minutes): tuna-desktop ~16,147, tunaos-packages ~9,331,
tuna-mail ~7,091, escape-hatch ~5,584, gtk-office-suite ~3,657, spindle
~3,206, tunaOS ~2,473, Tavern ~630. tunaOS 7-day runner-minutes
(2026-12-14..20): Build Icefish 2320.6, Build Bonito 1155.4, Attest SBOMs
605.0, Build Marlin 333.7. Matrix workflows with `max-parallel` today:
tunaOS 6 (values 1, 4, 6, 8, 25), tuna-mail 1 (1), escape-hatch 2 (3, 8),
tunaos-packages 6 (1, 8); tuna-desktop, installer, spindle and
gtk-office-suite none (measurement.md serialization audit, 2026-12-20).

Already resolved, not fan-out work: push+PR double runs and concurrency
scoping ([workflow-consolidation.md](workflow-consolidation.md) section 4).

## Ranked consolidation list

Rank = slot and queue cost avoided per unit of work. Each item is a
Hive-ready issue to file **in the owning repo**, not an edit from here.

| # | Target | Change | Class | Measurement gate (scripts/measure.py, slot-budget.py) |
|---|---|---|---|---|
| 1 | tuna-desktop `ci` (37 jobs/run) | Collapse micro-jobs into 2-4 sequential-step jobs behind a fast `needs:` gate job; keep GUI session lanes (marlin-vm, desktop-proofs) separate per [slot-budget.md](slot-budget.md) | merge small jobs; cheap gate job | jobs/run 37 -> <=4 (+GUI lanes); job-min/run vs 15-22; median wall vs ~70m; queue wait p50/p90 |
| 2 | installer E2E/Flatpak (12-16 jobs, 144-149m wall, 7-9m max job) | Gate first, merge the short jobs into sequential steps; investigate queue wait, since job-min is only 32-44 | merge small jobs; cheap gate job | wall vs 144-149m; job-min vs 32-44; queue wait |
| 3 | escape-hatch E2E Migration (24 jobs, 690 job-min) | Add `max-parallel` (policy below); check for near-identical cells | matrix cap | peak concurrent slots; job-min/run |
| 4 | tuna-desktop `ci`, installer, spindle, gtk-office-suite | Two-tier split: fast `pull_request`, heavy `merge_group` ([job-fanout.md](job-fanout.md#merge-queue-use-githubs-tier-the-checks)); tuna-desktop first | path-filter / tiering | PR-tier jobs/run, queue wait; merge-queue wall |
| 5 | tunaOS Build Icefish/Bonito/Marlin (16 jobs, 308-338 job-min) | Explicit `max-parallel` so one run cannot take the pool; no job merging (build-bound) | matrix cap | peak slots from slot-budget.py; job-min unchanged |
| 6 | gtk-office-suite PR | Quantify first (jobs/run, setup fraction missing), then merge lint/unit micro-jobs; path-filter dimensions | data gap, then merge | fill the table row, then before/after |
| 7 | spindle CI / compliance | Compliance schedule change under test in [measurement.md](measurement.md) (#91); Rust gate per ci#25 | existing work | see #91 table |
| 8 | Tavern, tunaos-packages, tuna-mail | Fill data gaps; no consolidation claim without per-job data | data gap | slot-budget.py output |

The fail-fast, matrix size/max-parallel, and path-filterable fields can be
audited with the command above. Their per-workflow values are not copied
into this table yet; a `workflow-audit.py --repos ...` run is still needed.
The audit is read-only and requires `gh` for remote repositories. Matrix
sizes report the base Cartesian product (or include row count for
include-only matrices) and expose include/exclude row counts so those
adjustments are visible.

## max-parallel cap policy (proposed defaults)

Derived from the 180 cap and the 15% headroom proposal in
[slot-budget.md](slot-budget.md) (p95 concurrency <= ~153). These are
starting values to tune with `slot-budget.py` data, not measured optima.

1. **Any matrix that can exceed 8 cells sets `max-parallel`.** No
   matrix runs uncapped.
2. **Image-build matrices (tunaOS, tromso, ohio): `max-parallel` <= 8**,
   about 4% of the cap each. Existing values go up to 25
   (measurement.md); lower them unless the owner records a reason.
3. **VM/E2E matrices (escape-hatch Migration, installer): <= 6.**
4. **Test/lint matrices of short cells: do not cap, merge them
   instead** ([job-fanout.md](job-fanout.md) rule 1). A cap on cells
   under 5 minutes only lengthens wall time.
5. **Org ceiling.** Summed caps of workflows that can run at once should
   stay under the 153 headroom line. Priority and release image builds
   are not delayed by caps on lint (build-farm.md queue-control rule).
6. **fail-fast: true** on PR matrices; `false` on nightly/soak.
7. Caps are recorded per workflow in the owning repo's issue, with the
   before/after slot-minutes and queue wait.

## Self-hosted migration note per workflow

Trusted work only (fork-PR code never runs on karnataka/bihar;
ephemeral runners only, [../AGENTS.md](../AGENTS.md)). Bihar has 4
runners, so migrations are small. See
[self-hosted-bang-for-buck.md](self-hosted-bang-for-buck.md).

| Workflow | Fan-out to reduce | In-job parallelism to increase | Hosted or self-hosted |
|---|---|---|---|
| tuna-desktop `ci` | 37 micro-jobs into 2-4 | cargo/nextest `-j` inside merged jobs | Stay hosted; merge-queue lane only if measured |
| installer | short jobs into sequential steps; gate first | build/test parallelism inside the job | Stay hosted; E2E/VM on trusted runs is a later candidate |
| tunaOS image builds | cap the matrix, do not merge cells | build `-j`, layer cache, local cache | Best self-hosted candidate (schedule/push); measure GHCR push first |
| escape-hatch Migration / nightly | cap Migration at <=6 | internal parallelism if CPU profile is single-core-bound | Trusted dispatch/schedule, KVM-shaped; after the Android experiment |
| tuna-mail Build-Android | n/a (8 jobs, long legs) | `gradle --parallel`, build cache | Guinea pig on bihar, push lane |
| gtk-office-suite | merge lint/unit micro-jobs once quantified | per-document parallelism inside the job | Stay hosted; display-bound part only per slot-budget.md |
| spindle | none until measured | nextest / cargo test threads | Push lane only; PR lane hosted |
| tunaos-packages | none recorded | n/a | Konflux candidate per bang-for-buck; no fan-out claim |
| Tavern | no data | no data | no data |

## Acceptance status for #6

| Item | Status |
|---|---|
| Audit table with dated data and methodology | Repo-level and available per-workflow jobs/run median/p90 recorded above from 2026-12-21 run 50813059982 (latest 200 runs per repo; partial); gtk-office-suite, spindle, and tunaos-packages table values are repo aggregates. Setup fraction remains a gap until the run's setup-timing output is copied here. Tavern was not in that run. |
| Ranked consolidation list | Done above; workflow matrix settings (including fail-fast) and path-filterability can be audited, but their values are not yet copied into the table; a `workflow-audit.py --repos ...` run is needed |
| Hive-ready issues filed in owning repos | **Not done.** Needs access outside this repo; maintainer or follow-up. Rows 1-3 above are the issue content |
| Cap policy recorded | Done above (proposed defaults) |
| Self-hosted migration note per workflow | Done above |
