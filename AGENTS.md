# AGENTS.md — tuna-os/ci

Org-wide agent guidance is canonical in
[tuna-os/.github](https://github.com/tuna-os/.github) (AGENTS.md
there). Read it first; this file only adds repo-local rules.

## Repo-local rules

- **Hive-first.** Shape Hive-ready issues (clear scope, acceptance
  criteria, measurement gate) instead of opening competing PRs that
  claim Hive's actionable pool and flood CI. Don't close
  already-built PRs to make room; consolidate.
- **CI-light.** One CI run per group where possible; batch pushes;
  cancel superseded PR runs; never re-run suites just for status.
- **Measure before/after.** Every CI change records baseline and
  follow-up (queue wait, runner-minutes, wall time) in
  docs/measurement.md or the tracking issue. No vibes-based claims.
- **Security line.** Fork-PR code never runs on karnataka
  containers. Self-hosted = trusted work only until VM-isolated
  runners exist. Ephemeral runners only; no persistent runners.
- **Delineation.** .github = org profile/guidance; bst-ci =
  BuildStream reusable workflows; this repo = runner infra,
  non-BST reusable workflows, org automation, measurement,
  coordination. Link, don't duplicate.
- **Commits.** `<type>(<scope>):` subject, `Assisted-by:` trailer
  for agent work, never `Co-authored-by:` for agents.
- **Evidence saved.** Baselines and research go in-repo with
  sources and dates so they never need re-gathering.
