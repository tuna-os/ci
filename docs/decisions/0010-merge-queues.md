# 0010 — Which repositories get a merge queue

- **Status:** accepted, 2026-12-22. James: "add merge queues to everything
  that would benefit".
- **Reversibility:** delete the repository's "merge queue" ruleset.
- **Related:** [../workflow-consolidation.md](../workflow-consolidation.md),
  [../job-fanout.md](../job-fanout.md#merge-queue-use-githubs-tier-the-checks)

## Why

A queue tests a pull request on top of the newest `main` before it merges. It
prevents one thing: two pull requests that pass alone and break `main`
together. It costs one more CI run per merge, on a runner pool that is often
full. So a repository gets one when such breaks happen, not because it is busy.

## Decision

All repositories with 8 or more merges in the week to 2026-12-22 were checked.

| Repository | Queue | Reason |
|---|---|---|
| tunaOS, tuna-desktop | on before | |
| hive-lite | on, 2026-12-22 | hive-lite#261 and hive-lite#263 broke the build together |
| escape-hatch | on after escape-hatch#629 | escape-hatch#557 and escape-hatch#571 broke the tests together |
| tunaos-packages | no | the one failure of its required checks on `main` was a network timeout. Two workflows arm auto-merge with `GITHUB_TOKEN`; test first that this starts `merge_group` runs, or the queue stalls as it did once before |
| installer | no | the failures on `dev` this month were downloads that KDE's server or the registry refused. Screenshot jobs also push to `dev`, and each push restarts a queue |
| spindle, corral | no | `main` fails in single end-to-end rigs, not in the required checks |
| gtk-office-suite | not yet | its required checks run on Konflux, which does not test queue branches, and a second run per merge does not fit on bihar now |
| the rest | no | few or no failures of required checks on `main`, or no required check to run |

## Rules

- The queue only protects what a **required** check runs on `merge_group`. In
  escape-hatch the only required check was the proof gate, which printed a
  message in the queue, so the queue alone would have caught nothing. Now it
  waits for the tests there.
- Add the `merge_group` trigger to `main` before the ruleset. Without it every
  queued pull request waits for the 60-minute timeout.
- Settings: `ALLGREEN`, squash, up to 4 built and 5 merged at once, no bypass.

## Look again when

A repository's `main` breaks from two pull requests that each passed.
