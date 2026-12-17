# Jobs vs runs: fan-out strategy

> Current status: [../STATUS.md](../STATUS.md) (dated; supersedes
> stale figures in this dated research doc).

Filed 2026-12-17. The hosted pool limit is **60 concurrent jobs**,
not runs (screenshot 2026-12-17 12:27 EST: 60/60 jobs in use while
~21 runs were active — see [evidence.md](evidence.md)). Every
matrix cell is a job, and every job pays full setup overhead.
Fan-out is therefore a first-class cost, not a free parallelism
knob.

## The cost model

Each job consumes:

1. **One of 60 slots** for its whole lifetime, including queueing
   behind nothing — a 2-minute job blocks a slot a 60-minute image
   build needs.
2. **Setup overhead**: runner provisioning, checkout, toolchain
   install, cache restore, container/image pull. Often minutes,
   paid even for tiny work (a lint, a single test file, a version
   check).
3. **Teardown**: cache save, artifact upload, log flush.

A workflow fanning out to 30 matrix jobs of 3 minutes each, with
2 minutes setup each, burns 30 slots and ~60 slot-minutes of pure
setup to do 90 minutes of work — and starves every other repo
while doing it. The same work as 3 sequential jobs on one runner
pays setup 3 times, not 30.

## Audit first (per workflow)

For top workflows (phase-0 data, [measurement.md](measurement.md)):

- jobs/run (median, p90) and matrix dimensions driving it
- median/p90 job duration; **setup fraction** (time to first real
  step ÷ job duration)
- slot-minutes per run (sum of job durations) vs wall time
- failure distribution: do most cells pass trivially while one
  cell does the work?

Red flags: median job <5 min, setup fraction >30%, jobs/run >20
with mostly-identical cells, matrices over dimensions that rarely
change (old distros, arch × desktop × variant cross-products).

## Rules

1. **Consolidate small jobs.** Merge tiny checks into fewer jobs
   with sequential steps on one runner (lint + format + unit smoke
   in one job). Steps are free; jobs cost slots + setup.
2. **Shard/matrix only when job duration >> setup.** Rule of thumb:
   split only if each shard still runs ≥10–15 min of real work.
   Below that, parallelism buys wall time with other repos' queue
   wait.
3. **Cap heavy matrices with `max-parallel`.** Image builds and
   other slot-hungry matrices get an explicit cap so one workflow
   can't take all 60 slots. Coordinate caps here, not per-repo
   guesswork.
4. **`fail-fast: true` by default** for PR matrices (cancel sibling
   cells on first failure); disable only where full-matrix results
   are the point (nightly/soak).
5. **Cheap gate before fan-out.** A single fast job (`needs:`)
   validates inputs, path filters, and basic buildability before
   the matrix spawns. Don't fan out 30 jobs to discover a typo.
6. **Path-filter matrix dimensions.** Compute the matrix from
   changed paths (dynamic matrix via `fromJSON`) so a docs change
   doesn't build every desktop, and a one-package change doesn't
   rebuild the world.
7. **Tier by event (Rust model).** Small subset per PR push, full
   matrix on merge queue / main / nightly, rollup low-risk PRs.
   See [best-practices.md](best-practices.md).
8. **Composite actions / reusable workflows don't reduce slots.**
   They cut duplication, not job count. A reusable workflow with a
   20-cell matrix still costs 20 slots. Consolidate jobs first,
   then deduplicate YAML.
9. **Cancel superseded runs** — codified org default
   (2026-12-17, issue #16), PR-only so main pushes are never
   cancelled mid-flight:

   ```yaml
   concurrency:
     group: ${{ github.workflow }}-${{ github.ref }}
     cancel-in-progress: ${{ github.event_name == 'pull_request' }}
   ```

   A superseded PR matrix holds slots for work nobody will
   read; a cancelled main/release run loses publish state.
   Reusable-workflow stub: `.github/workflows/reusable-ci.yml`.

## Self-hosted / larger runners invert the tradeoff

On 4-vCPU hosted runners, fan-out is how you get parallelism. On
karnataka/bihar (32c/24t) or a larger runner, **fewer, bigger jobs**
win: one job using 16–32 threads with warm cache beats 16 jobs
each paying setup and cold cache. When migrating a workflow
self-hosted ([runner-plan.md](runner-plan.md)), re-tune fan-out
down and parallelism-within-job up (build `-j`, test sharding
inside the job, sccache/local cache). Don't lift a hosted-shaped
matrix onto self-hosted unchanged.

## Coordination

Fan-out audit + caps are tracked in this repo's issues; per-repo
changes land as Hive-ready issues in those repos with before/after
slot-minutes and queue wait ([measurement.md](measurement.md)).
