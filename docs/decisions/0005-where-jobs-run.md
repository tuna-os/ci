# 0005 — Where jobs run: hosted first, AWS for long builds, Konflux for Utah packages

- **Status:** accepted, 2026-12-22. Which jobs move to AWS, and in
  what order, is [0004](0004-runs-on-rollout.md); this record is why each
  kind of work runs where it does.
- **Made by:** Claude, working for the maintainer, who asked for the
  biggest wins to move to RunsOn and for the reasons to be written here.
- **Reversibility:** every move has a switch back, listed below.
- **Builds on:** [0001](0001-build-farm.md) (GitHub Actions stays the
  front door), [0003](0003-konflux-admission-cap.md) and 0004.
- **Setup and prices:** [../runs-on-aws.md](../runs-on-aws.md).

## Goal

Merge more pull requests per hour. On 2026-12-22 at 02:53 UTC the largest
delay was waiting for a GitHub-hosted runner: about 270 jobs queued, 45
running, the oldest waiting 25 minutes. A larger hosted limit (500 jobs)
is expected; no date is known.

## Decision

> Replaced by the table in [0007](0007-runner-groups.md), which is measured.

| Work | Runs on | Reason |
|---|---|---|
| Pull request checks, and anything short | GitHub-hosted | Free for public repositories. More parallel jobs is what the 500 limit gives, so split long checks into parallel jobs |
| Builds that reach the 6-hour hosted limit | AWS through RunsOn | More cores and no 6-hour limit. At most 8 machines run at once, so only the longest jobs go there |
| Utah RPM packages | Konflux, on bihar | Already works there with a shared cache |
| Pull requests, from forks or not | Never on AWS | Untrusted code; see 0004 |

### Wave 1: the longest Package Factory chains

The maintainer asked for the biggest wins to move, so the four longest
chains were dispatched by hand. All are in wave 1 of 0004. Durations are
job times from recent scheduled runs, counting each continuation as its own
job. "Passed" is how many of those jobs succeeded.

| Job | Average | Longest | Passed | State on 2026-12-22 |
|---|---|---|---|---|
| `hummingbird-x86_64` | 247 min | 361 min | 0 of 24 | Building on AWS, [run 50961883760](https://github.com/tuna-os/tunaos-packages/actions/runs/50961883760) |
| `hummingbird-aarch64` | 222 min | 363 min | 0 of 24 | Dispatched for AWS, [run 50964551098](https://github.com/tuna-os/tunaos-packages/actions/runs/50964551098) |
| `gnome50-alma10-x86_64` | 176 min | 360 min | 2 of 3 | Dispatched for AWS, [run 50964694816](https://github.com/tuna-os/tunaos-packages/actions/runs/50964694816) |
| `gnome50-el10-x86_64` | 141 min | 360 min | 0 of 3 | Dispatched for AWS, [run 50964679862](https://github.com/tuna-os/tunaos-packages/actions/runs/50964679862) |

The other GNOME chains average 58 to 73 minutes and none ran past 191, so
they stay hosted for now. The XFCE chains take about 15 minutes and gain
little.

BuildStream core builds (wave 2) get their switch now, but no trial until
wave 1 has results.

**Faster machines do not fix failing packages.** Most of these chains
fail on hosted runners. Not every failure is the time limit, so a red
AWS run is not by itself a reason to move back. Compare packages built.

### Splitting beats bigger machines for short checks

tuna-desktop's `check` job took about 17 minutes. Splitting it into three
parallel jobs ([tuna-desktop#2214](https://github.com/tuna-os/tuna-desktop/pull/2214))
gives 9 minutes, on free runners.

## Konflux: is a warm Utah rebuild reasonable?

Measured on 2026-12-22 with four packages, each built once with an empty
cache and once with a full one:

| Package | Cold | Warm |
|---|---|---|
| gtksourceview4 | 585 s | 209 s |
| flite | 605 s | 182 s |
| libcue | 524 s | 216 s |
| totem-pl-parser | 565 s | 233 s |

- At 16 builds at a time, 399 packages at the warm speed is about
  1.5 hours. This is an estimate from four packages, not a measured full
  rebuild.
- 109 to 193 seconds of each warm build goes to working out dependencies,
  even when nothing changed. [utah-packages#1598](https://github.com/tuna-os/utah-packages/pull/1598)
  tries to skip that. It has **not** been tested in a real build yet and
  must not merge before it has.
- Any change under `.tekton/`, `tools/` or `config/` there rebuilds every
  package without the cache, so batch such changes.

## Limits we hit

- **karnataka's disk is a shared limit.** On 2026-12-22 at 03:30 UTC its
  Kubernetes server lost its leader lease and restarted, after minutes of
  slow database writes. One agent's build was reading and writing about
  610 MB/s just after the restart; it is the likely cause, not a proven
  one. The agent limits were cut (18 to 14, and 10 to 6). This is another
  reason to send heavy builds elsewhere.
- **Test cluster build changes in a real build.** A build-step change
  tested only locally broke every Utah build until
  [utah-packages#1597](https://github.com/tuna-os/utah-packages/pull/1597).

## What would change this

- **Keep a chain on AWS** if it builds at least twice the packages in the
  same time as hosted. If it does not, it goes back.
- Results go in [../measurement.md](../measurement.md#runson-trial-2026-12-22).
- Revisit when the hosted limit rises: a shorter queue does not remove
  the 6-hour limit, so the long builds should still gain from AWS.

**Way back:** dispatch the chain again with `runner=hosted`. That cancels an
AWS run of the same chain that is still going, and needs no commit.
