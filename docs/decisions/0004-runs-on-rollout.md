# 0004 — RunsOn rollout: which jobs move to AWS, in what order

- **Status:** accepted, 2026-12-22. James: ready to roll RunsOn out to the
  other large jobs, and this repository is where that is researched, decided
  and set.
- **Reversibility:** each wave has its own switch; a later record can replace
  this one.
- **Related:** [0001-build-farm.md](0001-build-farm.md),
  [../runs-on-aws.md](../runs-on-aws.md)

## Decisions

1. **Settings live here.** [`.github/runs-on.yml`](../../.github/runs-on.yml)
   defines the machines for every repository (stack parameter
   `RunnerConfigAutoExtendsFrom=ci`). A repository's own runner of the same
   name still wins, so remove those copies as each repository moves.
2. **Only trusted events go to AWS:** `schedule`, `workflow_dispatch`, `push`
   to the default branch, and `merge_group`. Never `pull_request` or
   `pull_request_target`, from a fork or not. The workflow's `runs-on`
   expression must check the event, not only a variable.
3. **The app is installed on selected repositories:** `ci` (for the settings)
   and the repositories of the waves that are on.
4. **One wave at a time.** The next starts when the one before has
   before/after numbers in [../measurement.md](../measurement.md) and spend
   is under $30 a day.

## Waves

Minutes per day in jobs of 30 minutes or more, trusted events only. Cost is
an upper bound: it assumes AWS is no faster than the hosted runner.

| Wave | Jobs | Min/day | Longest | Pool | Cost/day, at most | Switch |
|---|---|---|---|---|---|---|
| 1 | tunaos-packages Package Factory: schedule 2,090, push 2,056 | 4,146 | 363 | `chain-*` | $27 | schedule: variable `PACKAGE_FACTORY_RUNNER=runs-on`; push: needs a change |
| 2 | BuildStream core builds: ohio 697, tromso 784, brussels 258 | 1,739 | 348 | `bst-amd64` | $11 | needs a runner input in bst-ci `multirunner-build.yml`, which ohio calls; check tromso and brussels |
| 3 | VM tests: tunaOS Image installer 2,327, escape-hatch migration E2E 311 | 2,638 | 70 | `kvm-amd64` | $11 | needs a change in each; see below |
| 4 | tuna-desktop `ci`: merge queue 4,675, push 2,096 | 6,771 | 77 | `kvm-amd64` | $27 | trial on `journey` only, then decide |

All four together could pass the $900 a month planned for builds and
RunsOn's $40 daily budget. That is why they go in order.

- **Wave 1's schedule figure is high.** It covers days when the nightly still
  ran; the nightly is paused (tunaos-packages#1322) and only the weekly run
  remains.
- **Wave 3 is about the queue.** Image installer jobs waited 196 minutes at
  the median and 343 at p90, then ran for about 40.
- **escape-hatch needs a small change first.** Its variable `E2E_RUNSON_SPEC`
  exists, but it also moves pull request runs from branches in the repository
  (forks are already skipped there). Add the event check before setting it.
- **Wave 4 revises the guide,** which kept `ci` hosted as many short jobs. The
  merge queue has about two jobs a run over 30 minutes. A trial has to show a
  gain first.

## Not moving

| Job | Why |
|---|---|
| Anything on `pull_request` (tunaOS Build Icefish 4,131 min/day, tuna-desktop `ci` 2,122, tideforge 1,845) | Untrusted code |
| tunaOS image builds | An earlier ISO build was slower on AWS (48m18s against 38m46s), and pushing images out costs $0.09/GB |
| Windows E2E, gtk-office-suite soak | Not assessed yet |

## Not tested yet

- `bst-amd64` and `kvm-amd64` have not run a job. The first job of waves 2 and
  3 has to prove its pool, including that the runner user can open `/dev/kvm`.
- Whether AWS is faster: the pilot is
  [run 50961883760](https://github.com/tuna-os/tunaos-packages/actions/runs/50961883760),
  still going when this was written.

## Method

hive-lite's `ci-cost` cache on karnataka, read 2026-12-22: about ten days of
runs per repository. For each workflow and event, the minutes in jobs of 30
minutes or more in the sampled runs, scaled to all its runs. Some workflows
had only one to three sampled runs (tuna-desktop push, Image installer
schedule), so treat those as rough. Prices: $0.39 an hour for 16 vCPUs with
disk; about $0.25 for 8 vCPUs, an estimate.
