# 0008 — Should Utah's packages overflow from Konflux to AWS?

- **Status:** 2026-12-22: **on.** The trial passed: see [Trial](#trial-2026-12-22).
  bihar builds small packages in memory since 13:48 UTC
  ([cluster#90](https://github.com/tuna-os/cluster/pull/90)), and 94 more since
  19:21 ([cluster#101](https://github.com/tuna-os/cluster/pull/101)).
- **Question from James:** can Konflux scale out on AWS, if that is cheaper or
  faster?

## Answer so far

**Faster: yes, 3 to 6 times in these tests. Cheaper: no, but it costs little.**
One 16-vCPU spot machine finished 113 to 117 packages an hour on disk and up to
228 with the build folder in memory. At home the limit of 8 builds gives about
39 an hour, with no bill per job. A full rebuild of 256 packages would take one
machine 1 to 2.5 hours and cost $1 or less, instead of about 6.5 hours. That is
an estimate from the 32 packages below.

**Try the free gain first:** the build folder in memory cut the median package
from about 390 to 155 seconds. bihar has the memory for it.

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

## Test 2

[Run 51057206465](https://github.com/tuna-os/ci/actions/runs/51057206465), the
same 32 packages, all on spot:

| Build folder | At once | Built | All done | Median package | Memory, most | Cost |
|---|---:|---:|---:|---:|---:|---:|
| Disk | 16 | 31 | 979 s | 399 s | 9 GiB | $0.121 |
| Disk | 16 | 31, then AWS took the machine back | not finished | 351 s | not measured | $0.139 |
| Memory | 16 | 32 | 1,980 s | 157 s | 26 GiB | $0.228 |
| Memory | 16 | 32 | **505 s** | 147 s | 27 GiB | **$0.071** |
| Memory | 24 | 32 | 529 s | 210 s | 41 GiB | $0.077 |

- **The gain is real.** Three memory runs with 16 at once had medians of 147 to
  162 s. Three disk runs had 351 to 399 s.
- **24 at once is no better than 16** on 16 vCPUs.
- **One stalled package can triple the bill.** `libsoup3` took 1,980 s in one run
  and was not among the slowest in the other. The cause is not known.
- **A build can start without its package manager.** `gnome-bluetooth` failed and
  `libthai` had to be tried again with "No package from ['dnf5', 'dnf4', 'yum']
  found". That may also be what hit `libtevent` in test 1. The cause is not
  known.

At home the long pauses are disk work too. In one 13-minute build
(`libosinfo`), installing the dependencies took 446 s. Each build also spends
25 to 40 s writing mock's root cache, which is deleted with the pod.

## What stands in the way

- **Konflux's own scaler has no spot support.** We found none in the AWS code of
  its multi-platform-controller, and our cluster does not run that controller.
  On-demand machines cost two to three times as much.
- **Joining AWS machines to our cluster gives them access to it.** A machine
  that joins k3s gets cluster credentials, and it runs package build scripts.
  That needs a separate, limited setup before any trial.
- **Machines are reclaimed.** One package is a small loss, so this work suits
  spot better than long builds do.

## The overflow machine

On 2026-12-22 at 17:10 UTC, 395 package builds waited behind 5 at a time on
bihar: about 10 hours of work. The answer is one spot machine (16 vCPUs, 128 GB,
$0.34 to $0.40 an hour) that joins the home cluster as node `aws-utah`.

- **It is a RunsOn job** (`.github/workflows/konflux-aws-node.yml`). So the spend
  guard counts it, the budget stop covers it, no new AWS keys exist, and GitHub
  ends it after 4 hours at the latest.
- **`scripts/konflux-aws-node.py` on karnataka starts it** when 60 or more builds
  wait, at most 3 times a day. It lends the queue 16 slots while the machine is
  Ready and takes them back when nothing waits or the machine is in its last 70
  minutes. An idle machine ends itself after 15 minutes.
- **Every package builds in memory there**, up to 8 GiB each, except
  `intel-media-driver-free`, `linux-firmware`, `mozjs140` and `webkitgtk`.
- **It loads the factory packages before it joins:** the image that is published
  at that moment, checked by signature and checksum and kept in memory. The first
  trial machine lacked them, so `gtk4` and `python-pydantic` failed and other
  builds may have used another version of a dependency.
  Changed on 2026-12-24: until then the workflow and the home machines were both
  fixed to the image of 2026-12-12, and `libmediainfo` failed because it needed a
  newer `libzen`. The home machines now refresh theirs every 6 hours
  (tuna-os/cluster#124), so the two can differ for up to about 10 hours. That
  costs some cache misses.
- **Switch:** variable `KONFLUX_OVERFLOW_RUNNER=runs-on` in this repository. The
  spend guard deletes it at the credit limit.

**What a break-in could reach.** Package scripts run as root on the machine, as
they do on bihar. From there they can act as this one node, read what its builds
can read (the registry login of `default-tenant`), and reach pods on karnataka.
The Tailscale policy lets the machine reach karnataka only, on ports 6443 and
8472. The Tailscale key works once and the cluster token ends
after an hour.

**When AWS takes the machine back**, its builds fail and need a new run.

## Trial (2026-12-22)

**Rule:** keep it if AWS and bihar together finish at least twice as many
packages an hour as bihar alone, for $5 at most.

bihar alone finished about 21 in the hour to 18:15 UTC, so the target was 42. From
18:34 to 19:22 UTC, 48 minutes:

| Machine | At once | New packages | Repeats for the tests below |
|---|---:|---:|---:|
| AWS | 16 | 49 | 41 |
| bihar | 5, then 3 | 6 | 3 |
| karnataka | 3 | 23 | 20 |

AWS and bihar finished 55 new packages, about 69 an hour, while nearly half of the
AWS builds were repeats. Cost: under $1 for 65 minutes of machine time. The
machine joins about 70 seconds after its job starts, 52 of them for the factory
packages. Its processor is the limit (106%), not its memory (25 to 43%).

### Cold and warm

Median seconds of the builds that succeeded, on AWS and karnataka (one warm run
on bihar took 707). "Whole" includes the clone and the waits between steps.

| Run | Builds | Whole | Build task |
|---|---:|---:|---:|
| First build | 24 | 288 | 222 |
| The same 24 again | 24 | 150 | 120 |
| First build with #1598 | 12 | 250 | 224 |
| 11 of them again with #1598 | 11 | 66 | 25 |

A warm build without #1598 still installs the whole build root, only to compute
the key of the result it then reuses. #1598 looks the result up first. In the two
logs we could read, that took 4 to 5 seconds on AWS.

- **AWS gains less than karnataka:** a warm run took 104 seconds there and 39 on
  karnataka, next to the cache.
- **`gvfs` and `libcdio-paranoia` took as long as without #1598** (157 and 148
  seconds). Their logs were deleted before we looked, so the cause is not known.

### What went wrong

- **The first machine had no factory packages.** Its 29 builds were run again.
  `gtk4` and `python-pydantic` had failed. Of the other 27, 11 gave the same
  cache key again and 14 another one, so the dependencies of those probably
  differed. `libglvnd` could not be built again (below), and `jpegxl` was still
  building when this was written.
- **`mozjs140` filled its 8 GiB** and failed. It builds on disk now.
- **`libglvnd` fails everywhere, not only on AWS.** GitLab compressed its
  archive anew, so its checksum changed. The files are those of the git tag. Of 41
  GitLab archives, `evtest`, `libglvnd`, `libmbim`, `plymouth` and `wireplumber`
  no longer match.
- **A build counted twice.** A PipelineRun made by hand must not carry the
  annotation `kueue.konflux-ci.dev/requests-konflux-utah-packages`: Kueue adds
  its own, and the run then needs two free slots. The label
  `tuna-os/urgent: "true"` puts it first.

## Next

1. Compare builds per hour in the next full rebuild. 42 packages that stayed
   under 4 GB now build in memory on bihar, 8 GiB at most each. All others stay
   on disk; `linux-firmware` needed 7.4 GB. bihar runs 5 builds at a time since
   13:15 UTC, because the builds kept its SSDs 93% busy (cluster#89). Raise
   that again only if the disk load drops.
2. Ask upstream whether mock's root cache can be off for these builds.
3. Merge [utah-packages#1598](https://github.com/projectbluefin/utah-packages/pull/1598)
   when the current rebuild is done. It changes the build scripts, so it rebuilds
   every package once.
4. Update five recorded checksums upstream (see the trial).
