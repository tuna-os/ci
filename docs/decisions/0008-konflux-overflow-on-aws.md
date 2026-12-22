# 0008 — Should Utah's packages overflow from Konflux to AWS?

- **Status:** open, 2026-12-22. The first test is done, the second is running.
  Nothing in production has changed.
- **Question from James:** can Konflux scale out on AWS, if that is cheaper or
  faster?

## Answer so far

**Faster: yes, about 3 times in this test. Cheaper: no, but it costs little.**
One 16-vCPU spot machine finished packages at about 117 an hour for $0.12 per
32 packages. At home the limit of 8 builds gives about 39 an hour, with no
bill per job. A full rebuild of 256 packages would take about 2.2 hours and
cost about $1 on one machine, instead of about 6.5 hours. That is an estimate
from the 32 packages below.

**Try the free gain first:** keep the build folder in memory. It made most
packages finish in half the time on AWS. It is not tested on our own cluster
yet.

## Test 1

[`scripts/konflux-rpm-bench.sh`](../../scripts/konflux-rpm-bench.sh) built the
same 32 Utah packages with the same tools image, 16 or 8 at a time:
[run 51049824973](https://github.com/tuna-os/ci/actions/runs/51049824973). At
home their median build step takes 13.5 minutes.

| Build folder | At once | Built | All done | 30 of 32 done | Median package | Cost |
|---|---:|---:|---:|---:|---:|---:|
| Normal disk (gp3) | 16 | 32 | 983 s | 821 s | 391 s | $0.120 spot |
| Memory | 16 | 32 | 1,080 s | 425 s | 162 s | $0.130 spot |
| Local NVMe | 16 | 31 | 971 s | 803 s | 358 s | $0.311 on demand |
| Local NVMe | 8 | 32 | about 2,180 s | not measured | not measured | $0.632 on demand |

- **Memory removes the disk wait.** Tasks waited for the disk 22% of the time
  on gp3 and 0% in memory. Memory use peaked at 28 GiB.
- **Slow downloads decide the total.** The last one or two packages spent 13 to
  27 minutes mostly in download steps. That is why memory is not faster for
  all 32.
- **NVMe is not worth it.** It was no faster than gp3, and AWS had no spot
  machine of that type, so it cost over twice as much.
- **One failure is unexplained:** `libtevent` on NVMe. Its log could not be
  read. The script now prints failures.

**Limits.** One sample per setup. The home rate covers the whole pipeline,
while the test only builds: it does not sign, scan or upload. So 3 times is the
most we can expect, not a promise.

## Test 2, running

[Run 51057206465](https://github.com/tuna-os/ci/actions/runs/51057206465)
repeats disk and memory twice each and tries 24 at once in memory. It shows
whether the difference is real or luck with downloads.

## What stands in the way

- **Konflux's own scaler has no spot support.** We found none in the AWS code of
  its multi-platform-controller, and our cluster does not run that controller.
  On-demand machines cost two to three times as much.
- **Joining AWS machines to our cluster gives them access to it.** A machine
  that joins k3s gets cluster credentials, and it runs package build scripts.
  That needs a separate, limited setup before any trial.
- **Machines are reclaimed.** One package is a small loss, so this work suits
  spot better than long builds do.

## Next

1. Read test 2.
2. If memory wins again, propose it for bihar in tuna-os/cluster. bihar uses
   about 20% of its 62 GB, so 8 builds should fit; measure before raising the
   limit.
3. Design the AWS overflow only if a full rebuild is still too slow after that.
