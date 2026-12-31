# 0007 — Three runner groups: what each is good and bad at

- **Status:** accepted, 2026-12-22. James asked for the strengths and
  weaknesses of the three groups, which jobs suit each, and a test.
- **Replaces** the "Decision" table in [0005](0005-where-jobs-run.md). The
  trust rules and the switches in [0004](0004-runs-on-rollout.md) still hold.
- **Reversibility:** every move has a variable or a dispatch input.

## Which group for which job

Take the first line that fits.

| The job | Group | Why |
|---|---|---|
| Runs a fork's code | GitHub-hosted | A fresh, isolated machine for every job. The other two are never allowed |
| Pull request check, under about 10 minutes, runs often | Konflux | Starts at once most of the time, and takes no GitHub slot |
| Any other pull request check | GitHub-hosted | Free, and up to 180 run at once. AWS never runs pull requests |
| Utah RPM packages | Konflux | Needs its signing and its cache; 254 of 256 finished builds passed |
| Compiles on all cores for more than 30 minutes | AWS, 16 vCPUs | About 3.5 times faster, no 6-hour limit |
| Boots a VM, on a schedule or on `main` | AWS, `kvm-amd64` | KVM works and there is no queue |
| A short helper in front of an AWS job | AWS, `small-amd64` | Otherwise the AWS job waits in GitHub's queue anyway |
| Pushes several GB out, or uses one core | GitHub-hosted | AWS charges $0.09/GB, and one core is no faster there |

## Strengths and weaknesses

| | GitHub-hosted | AWS (RunsOn) | Konflux (karnataka, bihar) |
|---|---|---|---|
| **Good** | Free; 180 at once; isolated, so safe for forks | Ready in 20 s; 16 cores; no 6-hour limit; KVM | No bill per job; often starts at once; local cache; signed builds |
| **Bad** | Queue; 4 cores; 6-hour limit | Costs money; 8 big machines at most; can be reclaimed mid-job | Two shared machines; bihar's slow internet; no KVM in a normal pod |
| **Runs out of** | Slots | Money, then the 128-vCPU quota | CPU, disk writes, and bihar's network |
| **Fails by** | Being cancelled at 6 hours | Losing the machine: 2 of 4 long builds | Overload: karnataka's Kubernetes restarted under heavy disk use on 2026-12-22 ([0005](0005-where-jobs-run.md#limits-we-hit)) |

## The test

One script, [`scripts/runner-bench.sh`](../../scripts/runner-bench.sh), ran
unchanged in the same Fedora image on every group, all requested within two
seconds at 10:50:51 UTC on 2026-12-22:
[run 51038582164](https://github.com/tuna-os/ci/actions/runs/51038582164) and
four PipelineRuns. Two samples each; both are shown. Seconds, lower is better.

| Runner | Cores | Wait to start | One-core unpack | All-core compile | 148 MB download | KVM | Cost |
|---|---:|---:|---:|---:|---:|---|---:|
| `ubuntu-24.04` | 4 | 318, 544 | 5.5, 6.8 | 51.3, 55.3 | 0.8, 0.5 | yes | free |
| `ubuntu-24.04-arm` | 4 | 490, 519 | 7.4, 7.5 | 46.7, 48.4 | 0.4, 0.5 | no | free |
| `chain-amd64` | 16 | 20, 20 | 5.3, 5.3 | 14.2, 14.6 | 0.7, 0.7 | no | $0.012 |
| `chain-arm64` | 16 | 22, 22 | 7.9, 7.8 | 13.0, 12.3 | 0.7, 0.6 | no | $0.012 |
| `bst-amd64` | 16 | 23, 23 | 5.3, 5.3 | 14.5, 14.3 | 0.7, 0.5 | no | $0.013, $0.044 |
| `kvm-amd64` | 8 | 20, 19 | 5.1, 5.2 | 21.0, 21.5 | 0.7, 0.7 | yes | $0.008, $0.009 |
| Konflux on karnataka | 8 of 32 | 0, 0 | 5.0, 4.6 | 19.2, 14.8 | 4.0, 2.4 | no | none per job |
| Konflux on bihar | 8 of 24 | 1 | 7.3 | 32.0 | 75.9 | no | none per job |

What it shows:

- **The queue is GitHub's weakness, not its machines.** The hosted jobs waited
  5 to 9 minutes to do about 2 minutes of work.
- **AWS wins on cores only.** Unpacking on one core takes the same time
  everywhere. Do not move single-threaded jobs for speed.
- **bihar is held back by its network.** 148 MB took 76 seconds. The second
  sample was still installing packages after 10 minutes and has no result.
- **karnataka is fast even when busy,** but its CPU was 93% used when the test
  was planned. Spare time there is not guaranteed.

**Limits of this test.** The compile is short. The disk figures are left out:
the AWS ones (over 5 GB/s) are faster than the disk we pay for (500 MB/s), so
they measured memory. The second `bst-amd64` cost more because a Fedora mirror
stalled for four minutes, which can happen on any runner.

## Waits and results over a longer time

| Group | Wait to start | Results |
|---|---|---|
| GitHub x64, 337 jobs, last 6 hours | median 9.2 min, p90 22.3 | not measured |
| GitHub arm, 47 jobs, last 6 hours | median 17.8 min, p90 36.2 | not measured |
| Konflux, tuna-os checks, 55 finished runs | median 0, p90 29.8 min | 44 passed; 64 more were cancelled, mostly replaced by a newer push |
| Konflux, Utah packages, 256 finished runs | median 240 min, p90 406 | 254 passed |

Utah's wait is its limit of 8 builds at a time when everything rebuilds. The
hosted sample covers eight busy repositories. Konflux keeps only recent runs.

## A helper job can undo the gain

An AWS job behind a small hosted job waits in GitHub's queue first. In
[tunaOS run 51037835036](https://github.com/tuna-os/tunaOS/actions/runs/51037835036)
a job that needs about 10 seconds waited more than 16 minutes, and the AWS test
behind it could not start. So `small-amd64` (2 vCPUs, about $0.03 an hour) is
for helpers in front of AWS jobs. Not for general use: it has the same quota.

Since 2026-12-31 the pool asks for 4 to 8 GB of memory
([#245](https://github.com/tuna-os/ci/issues/245)). Before, it named no amount,
and its `t3` and `t3a` families have 2-vCPU sizes with 0.5 to 2 GB.

## Checks that take seconds run on bihar

Since 2026-12-22 the `actions-security` checks (`lockfile`, `zizmor` and, where
a repository has them, `pinned-installs`, `job-installs` and `timeout-audit`)
run on bihar for a repository's own pull requests.

| | GitHub-hosted | Cluster, on bihar |
|---|---|---|
| Wait to start | 2 to 32 min | 0 to 1 s |
| Run time | 9 to 17 s per job | 19 to 36 s for all of them |

How it is built, so the next light check can copy it:

- **Own queue.** A PipelineRun labelled `tuna-os/light: "true"` takes one of six
  `pac-light` slots, not its repository's slot
  ([cluster#95](https://github.com/tuna-os/cluster/pull/95)). Without this it
  would wait behind that repository's 15-minute tests.
- **Never a fork.** The trigger needs `source_url == target_url`, and the file
  is read from the default branch. Each step checks the same thing again,
  because a maintainer's `/test <pipeline>` comment skips the trigger. Forks,
  the merge queue and pushes still use the GitHub jobs.
- **The token goes to pinned tools only.** `job-installs` and `timeout-audit`
  run scripts from the pull request, so they are a separate task with no token.
- **A git mirror on bihar's NVMe disk** (`/var/lib/tuna-ci-cache/actions-security`).
  A plain shallow fetch took 60 to 120 seconds while the machine was busy. The
  first run in a repository fills the mirror and takes 2 to 4 minutes.
- **Not for required checks yet.** The tunaOS required checks came back from
  the cluster on 2026-12-21, after it was overloaded and stopped reporting for
  over an hour. `actions-security` is required nowhere, so an outage delays a
  result and blocks nothing; `main` and the merge queue still check on GitHub.

Way back: delete the `if:` lines in `.github/workflows/actions-security.yml`.

Same result on both sides at the same commit: tunaOS #6020, #6024 and #6034,
installer #667, gtk-office-suite #3302, tunaos-packages #1468. In #6034 the
cluster answered 30 seconds after the push and GitHub after 31 and 32 minutes.
A broken lockfile and an unsafe workflow, added on purpose, both failed.

| Repository | Cluster check added | GitHub jobs off for own pull requests |
|---|---|---|
| tunaOS | [#6032](https://github.com/tuna-os/tunaOS/pull/6032) | [#6033](https://github.com/tuna-os/tunaOS/pull/6033) |
| installer | [#668](https://github.com/tuna-os/installer/pull/668) | [#669](https://github.com/tuna-os/installer/pull/669) |
| gtk-office-suite | [#3306](https://github.com/tuna-os/gtk-office-suite/pull/3306) | [#3307](https://github.com/tuna-os/gtk-office-suite/pull/3307) |
| tunaos-packages | [#1479](https://github.com/tuna-os/tunaos-packages/pull/1479) | [#1480](https://github.com/tuna-os/tunaos-packages/pull/1480) |

Not moved: tuna-desktop, where `ci-gate` needs the jobs, and Ratchet, which has
to run again when the `ratchet-raise` label changes.

## What moves next

Hosted hours come from sampled runs of 48 hours to 2026-12-22 10:45 UTC.

| Work | Hosted hours in 48 h | To | State |
|---|---:|---|---|
| tunaOS Image installer, nightly and push | 77 | `kvm-amd64` | On since 12:24 UTC on 2026-12-22 ([tunaOS#5997](https://github.com/tuna-os/tunaOS/pull/5997)). See the result below |
| Package Factory, weekly schedule | 32 | `chain-*` | On. The stalled download is fixed by [tunaos-packages#1466](https://github.com/tuna-os/tunaos-packages/pull/1466) |
| Build-chain fan-out, dispatch | 125 | `chain-*` | Needs a switch. The same chain is running on [AWS](https://github.com/tuna-os/tunaos-packages/actions/runs/51056798123) and [hosted](https://github.com/tuna-os/tunaos-packages/actions/runs/51056818072) to compare |
| BuildStream long jobs (tromso, brussels) | 35 | `bst-amd64` or karnataka | On: brussels for its final image, tromso for the whole image |
| iso-builder full matrix, dispatch | 37 | `kvm-amd64` | Not started |
| tuna-desktop `ci`, merge queue and dispatch | 150 | split first | Mostly short jobs; see 0005 |

### Results on 2026-12-22

**VM test, passed.** [tunaOS run 51041909068](https://github.com/tuna-os/tunaOS/actions/runs/51041909068)
ran one image (`bonito:niri`): all 14 install tests passed in 38 minutes for
$0.16, against 61 minutes hosted. A night has 76 of these, 8 at a time, so
expect about 6 hours and $12 a night. The last four nightly runs failed on
hosted runners; a faster machine does not fix those failures.

**tromso on one machine, passed.** The whole image built in 28.5 minutes for
$0.22 on AWS, and in 37 minutes on karnataka
([details](../buildstream-cache-aws.md#result-on-2026-12-22)).

Its real workflow, with the export, also passed
([run 51060224235](https://github.com/tuna-os/tromso/actions/runs/51060224235)),
after AWS took the first machine back at 27 minutes. That machine had already
saved 55 of the 60 missing elements. RunsOn retried on its own, on demand and
not on spot: 27.5 minutes, $0.39. A later run on spot built 14 elements and
took 25.7 minutes for $0.19
([run 51076340128](https://github.com/tuna-os/tromso/actions/runs/51076340128)).
The nightly uses AWS since 2026-12-22: `BST_RUNNER=runs-on` in tromso.

**Some servers refuse AWS addresses.** invent.kde.org answered 403 to one
machine and not to others. Do not fetch from such a server in every run: keep
the sources in the Actions cache, as tromso's job does now.

**brussels final image, passed on Ubuntu 26.04.** On the pool's Ubuntu 24.04
the export failed, most likely because of podman 4.9; 26.04 has 5.7. One run
each:

| Step | AWS ([run 51057869777](https://github.com/tuna-os/brussels/actions/runs/51057869777)) | Hosted ([run 51022327225](https://github.com/tuna-os/brussels/actions/runs/51022327225)) |
|---|---:|---:|
| Build the main element | 694 s | 660 s |
| Check out the image | 33 s | 145 s |
| Export | 606 s | 440 s |
| Whole job | **1,654 s**, $0.18 | **2,383 s** |

The nightly uses AWS since 13:28 UTC: `BST_RUNNER=runs-on` in brussels.

**Utah packages** on AWS are in [0008](0008-konflux-overflow-on-aws.md).

**Not everything fits.** RunsOn's budget is $40 a day and the quota is 8
machines of 16 vCPUs. Keep the order above and stop when spend passes $30 a day.

**Machines get reclaimed.** Two of the first four long builds lost theirs. Move
work only if a retry is cheap or progress is saved.

## Way back

Delete the variable (`VM_TEST_RUNNER`, `PACKAGE_FACTORY_RUNNER`, `BST_RUNNER`) or dispatch
with `runner=hosted`.
