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
    "$bin" "${args[@]}" > "$out/$end/$slug.$cmd.txt" 2> "$out/$end/$slug.$cmd.err" || {
      echo "::warning::buzzsaw $cmd failed for $repo" >&2
      rc=2
    }
  done
done
exit "$rc"
