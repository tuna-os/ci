#!/usr/bin/env bash
# Weekly read-only buzzsaw measure + diagnose snapshot (issue #54).
# Only `measure` and `diagnose` are run: never queue, unstick or --apply.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: buzzsaw-snapshot.sh [--dry-run] [--days N] [--end YYYY-MM-DD]
                           [--out-dir DIR] [--repos "owner/a owner/b"]

Runs read-only `buzzsaw measure` and `buzzsaw diagnose` per repo over a
window of N days (default 7) ending at --end (default today, UTC).
Writes <out-dir>/<end>/<repo>.{measure,diagnose}.txt (default out-dir:
buzzsaw-snapshot). Needs `buzzsaw` on PATH (or BUZZSAW_BIN) and GH_TOKEN.

  --dry-run   print the commands, run nothing, write nothing
  --help      show this help

A command that exits non-zero is retried once after BUZZSAW_RETRY_DELAY
seconds (default 60) to ride out transient GitHub 5xx errors. The first
attempt's stderr is kept in <repo>.<cmd>.err.1; only a failed retry counts
as a failure (exit 2).

A report in which buzzsaw estimated some runs starts with "ESTIMATE" and the
share of runs it estimated.

Default repos: tuna-os/tuna-desktop tuna-os/tunaOS tuna-os/gtk-office-suite
Exit 2: some repos failed (partial results). See docs/buzzsaw-snapshot.md.
USAGE
}

dry=0 days=7 end="" out=buzzsaw-snapshot branch=main
repos="tuna-os/tuna-desktop tuna-os/tunaOS tuna-os/gtk-office-suite"
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry=1 ;;
    --days) days="${2:?--days needs a value}"; shift ;;
    --end) end="${2:?--end needs a value}"; shift ;;
    --out-dir) out="${2:?--out-dir needs a value}"; shift ;;
    --repos) repos="${2:?--repos needs a value}"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 64 ;;
  esac
  shift
done

case "$days" in ''|*[!0-9]*) echo "--days must be a positive integer" >&2; exit 64 ;; esac
[ "$days" -gt 0 ] || { echo "--days must be a positive integer" >&2; exit 64; }
[ -n "$end" ] || end=$(date -u +%F)
start=$(date -u -d "$end - $days days" +%F) || { echo "bad --end date" >&2; exit 64; }
bin="${BUZZSAW_BIN:-buzzsaw}"
delay="${BUZZSAW_RETRY_DELAY:-60}"
case "$delay" in ''|*[!0-9]*) echo "BUZZSAW_RETRY_DELAY must be a non-negative integer" >&2; exit 64 ;; esac

rc=0
for repo in $repos; do
  slug="${repo//\//_}"
  for cmd in measure diagnose; do
    args=("$cmd" --repo "$repo" --branch "$branch" --since "$start" --until "$end")
    if [ "$dry" -eq 1 ]; then
      echo "buzzsaw ${args[*]} > $out/$end/$slug.$cmd.txt"
      continue
    fi
    mkdir -p "$out/$end"
    o="$out/$end/$slug.$cmd"
    if ! "$bin" "${args[@]}" > "$o.txt" 2> "$o.err"; then
      mv "$o.err" "$o.err.1"
      echo "::warning::buzzsaw $cmd failed for $repo; retrying once in ${delay}s" >&2
      sleep "$delay"
      "$bin" "${args[@]}" > "$o.txt" 2> "$o.err" || {
        echo "::warning::buzzsaw $cmd failed for $repo after retry" >&2
        rc=2
      }
    fi
    # Buzzsaw times a run by its elapsed time once its job fetch budget is
    # spent, and says so only on the last line. Put that first.
    note=$(grep -m1 '^estimate:' "$o.txt" || true)
    if [ -n "$note" ]; then
      printf 'ESTIMATE, do not compare with other snapshots. %s\n\n' "${note#estimate: }" \
        | cat - "$o.txt" > "$o.tmp" && mv "$o.tmp" "$o.txt"
      echo "::warning::buzzsaw $cmd for $repo is an estimate: ${note#estimate: }" >&2
    fi
  done
done
exit "$rc"
