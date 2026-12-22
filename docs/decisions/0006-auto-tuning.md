# 0006 — Limits tune themselves, from measurements

- **Status:** accepted in principle, 2026-12-22. James: the whole pipeline
  needs objective ways to find its best values, and hive-lite and CI should
  tune themselves. What is on and what is not is in the table below.
- **Reversibility:** every tuner has an off switch and keeps the hand-set
  limit as its upper bound.
- **Related:** [0003-konflux-admission-cap.md](0003-konflux-admission-cap.md),
  [0004-runs-on-rollout.md](0004-runs-on-rollout.md),
  [../slot-budget.md](../slot-budget.md)

## The rules

1. **One goal: merged PRs per hour.** A tuner may steer by something quicker,
   if that is shown to follow merges.
2. **Find the stage that is full, and tune that one.** Raising a limit
   anywhere else only makes a queue longer.
3. **A higher limit has to earn it.** Hold a limit, count what got finished
   while work was waiting, and compare it with the next limit up and down.
   Keep the higher one only when the gain is larger than the noise.
4. **Protect the host first.** Disk or memory pressure cuts a limit at once;
   it comes back in steps.
5. **Stay inside bounds a person set,** and log every change with its reason.
6. **No tuner spends money or moves a job to AWS by itself** until that wave
   has the before/after numbers decision 0004 asks for.

## What the measurements say (2026-12-22, about 05:00 UTC)

**GitHub's hosted runners are the full stage.** 167 to 170 jobs were running
against the limit of 180, and 301 to 342 were queued (12 repositories, two
samples).

| Repository | Running | Queued | Job wait, median / p90 (min) |
|---|---:|---:|---|
| tuna-desktop | 94–101 | 180–186 | 26–28 / 34–35 |
| tunaos-packages | 4–7 | 46–52 | 33 / 54–57 |
| tunaOS | 25–26 | 5–12 | 19–22 / 31 |
| escape-hatch | 20–21 | 24–75 | 23–24 / 32 |
| gtk-office-suite | 10–12 | 16–21 | 12–20 / 28–29 |

Waits are for jobs that started in the four hours before, from each
repository's unfinished runs and its last 25 finished ones.

**More agents did not finish more work** (hive-lite's school, last 60 hours):

| Agents running, hourly mean | Hours | Worker runs OK per hour | Hive PRs merged per hour |
|---|---:|---:|---:|
| 2 to 4 | 12 | 22.1 | 10.0 |
| 4 to 7 | 5 | 34.4 | 14.4 |
| 7 to 11 | 10 | 44.0 | 17.1 |
| 11 to 20 | 6 | 40.7 | 17.2 |

The hours differ in kind of work, so this is a reason to test, not a proof.
Worker runs that succeed follow merges (correlation 0.72 over 48 hours),
which is why the tuner steers by them.

**The cluster's queue for PR checks was empty** at the same moment: no run
waiting and none admitted, while its node bihar had CPU to spare.

## Each limit

| Limit | Tuned by | State |
|---|---|---|
| Agents at once | hive-lite `[tune] enabled`: rules 3 and 4 | on for school since 2026-12-22 06:02 UTC, between 6 and 14 (tuna-os/hive-lite#243) |
| Open PRs per repository | hive-lite `[tune] open_prs`: fewer new PRs in the heaviest repository while jobs wait over 15 minutes | on for school since 2026-12-22 06:02 UTC (tuna-os/hive-lite#244) |
| Cluster quotas (Kueue) | `sched-opt` on karnataka recommends every 6 hours | reports only. Its error on the last day was 44%, so it must not apply changes yet. The PR queue is not full, so there is little to gain now |
| Hosted or AWS, per wave | nothing yet | waits for the pilot's numbers (decision 0004) |
| Test shards and `max-parallel` | nothing yet | [slot-budget.md](../slot-budget.md): no new shards while p95 is above 153 |

## Next

1. Compare merged PRs per hour and median job wait for a day before and a day
   after the two hive-lite tuners are on. Record it in
   [../measurement.md](../measurement.md).
2. Move checks from the hosted pool to the idle cluster queue, starting with
   tuna-desktop, the repository with the most jobs. No tuner can do that part:
   it adds capacity, where the others only share it out.
3. Give Kueue quotas rules 3 and 4 when a quota is what holds work back.
