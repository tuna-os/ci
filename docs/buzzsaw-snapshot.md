# Buzzsaw snapshot (issue #54, first part)

Weekly read-only `buzzsaw measure` + `diagnose` for tuna-desktop, tunaOS and
gtk-office-suite, tracking **runner-min per merged PR** as the CI efficiency
KPI. Source evaluation: tuna-os/ci#54 (2026-12-18, read-only).

- Script: `scripts/buzzsaw-snapshot.sh` (`--help`, `--dry-run` print the plan).
- Workflow: `.github/workflows/buzzsaw-snapshot.yml` (Mondays 14:43 UTC).
  Builds hivecommons/buzzsaw at the pinned SHA
  `c3a1c62e8396129e301ecc1bdc169d426921ee0c`; the repo variable
  `BUZZSAW_REF` (full 40-hex SHA) overrides it, and an empty value skips
  with a warning. Results go to the
  step summary and a 90-day artifact; nothing is committed back.
- Read-only: only `measure` and `diagnose`; never `queue run`, `unstick`
  or `--apply`. The default token cannot read other repos' Actions data, so
  repos it cannot read yield warnings and partial results.
- The `--repo/--branch/--since/--until` flags were verified against the
  buzzsaw source at the pinned SHA (`cmd/buzzsaw/common.go`, shared by
  `measure` and `diagnose`); the token is read from `GH_TOKEN`.

## Baseline (window 2026-12-11 → 2026-12-18, branch main)

| Repo | Merged PRs | Heads/PR | Runner-min/merged PR mean | p50 | p90 | Total min (7d) | Queue wait p90 | Job fail / cancel |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| tuna-desktop | 128 | 2.27 | 187 | 52 | 322 | 28,682 | 398s | 9.9% / 17.1% |
| tunaOS | 61 | 1.69 | 240 | 149 | 583 | 28,397 | 676s | 8.3% / 12.4% |
| gtk-office-suite | 122 | 1.75 | 232 | 162 | 440 | 36,264 | 3s | 3.3% / 12.9% |

Use `measure` for the per-merged-PR figure and `diagnose` for sink ranking
(diagnose attributes more run types, so its min/head is higher).

## Trend

Append one row per weekly snapshot (compare against the baseline above).

| Window end | Repo | Runner-min/merged PR mean | p50 | p90 | Heads/PR |
|---|---|---:|---:|---:|---:|
| 2026-12-18 (baseline) | tuna-desktop | 187 | 52 | 322 | 2.27 |
| 2026-12-18 (baseline) | tunaOS | 240 | 149 | 583 | 1.69 |
| 2026-12-18 (baseline) | gtk-office-suite | 232 | 162 | 440 | 1.75 |

Out of scope here: unstick dry-run review with hive-lite, queue decision
(revisit after #2067/#2068 land and heads/PR is re-measured).
