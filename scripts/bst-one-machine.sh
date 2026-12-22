#!/usr/bin/env bash
# Build a whole BuildStream image on one machine: pull every element GHCR has,
# build only the rest. No chunks, no archive of the whole cache. It publishes
# nothing. Runs inside the bst2 container, in Tekton and on a runner alike.
# Why: docs/buildstream-cache-aws.md.
#
#   bst-one-machine.sh <work dir> <cache dir> <owner/repo> <commit> <image> <target> <builders>
set -euo pipefail

work=$1 cache=$2 repo=$3 commit=$4 image=$5 target=$6 builders=$7
BST_CI_COMMIT=05616a53413c3a163dd6230f568128072ebfb70b
ORAS_VERSION=1.3.0
ORAS_SHA256=6cdc692f929100feb08aa8de584d02f7bcc30ec7d88bc2adc2054d782db57c64

mkdir -p "$work" "$cache"
[ "$cache" = /root/.cache/buildstream ] || { mkdir -p /root/.cache; ln -sfn "$cache" /root/.cache/buildstream; }

fetch() { # <dir> <owner/repo> <commit>
  [ -d "$1/.git" ] && return
  git init -q "$1"
  git -C "$1" fetch -q --depth 1 "https://github.com/$2" "$3"
  git -C "$1" checkout -q FETCH_HEAD
}
mark() { local now; now=$(date +%s); echo "BENCH $1_seconds=$((now - last))"; last=$now; }

begin=$(date +%s) last=$(date +%s)
fetch "$work/src" "$repo" "$commit"
fetch "$work/bst-ci" tuna-os/bst-ci "$BST_CI_COMMIT"
if [ ! -x "$work/bin/oras" ]; then
  mkdir -p "$work/bin"
  curl -fsSL -o "$work/oras.tgz" "https://github.com/oras-project/oras/releases/download/v$ORAS_VERSION/oras_${ORAS_VERSION}_linux_amd64.tar.gz"
  echo "$ORAS_SHA256  $work/oras.tgz" | sha256sum -c - >/dev/null
  tar -xzf "$work/oras.tgz" -C "$work/bin" oras
fi
export PATH="$work/bin:$PATH"
cd "$work/src"
bst=(bst --no-interactive --config "$work/src/buildstream-ci.conf" --builders "$builders")
mark setup

"${bst[@]}" show --deps all --format '%{name}=%{full-key}' "$target" 2>"$work/show.log" \
  | grep -E '^[^ ]+=[0-9a-f]{64}$' > "$work/plan" || { tail -30 "$work/show.log"; exit 1; }
sed 's/^[^=]*=//' "$work/plan" > "$work/keys"
mark plan

script=$work/bst-ci/scripts/element_cache.py
base=$(python3 "$script" ref "$repo" "$image" "")
python3 "$script" pull "$cache" "$base" --plan-keys "$work/keys" --missing "$work/missing" > "$work/pull.log" 2>&1 \
  || { tail -30 "$work/pull.log"; exit 1; }
grep '^element cache:' "$work/pull.log" || tail -5 "$work/pull.log"
echo "BENCH elements=$(wc -l < "$work/keys") not_in_ghcr_or_local=$(wc -l < "$work/missing") cache_gb=$(du -s --block-size=1G "$cache" | cut -f1)"
mark pull
[ "${PULL_ONLY:-}" = 1 ] && exit 0

rc=0
"${bst[@]}" build "$target" > "$work/build.log" 2>&1 || rc=$?
sed -i 's/\x1b\[[0-9;]*m//g' "$work/build.log"
grep -E '^ +(Pull|Build) Queue:' "$work/build.log" | tail -2 || true
mark build
grep -E '\]\[ *build:[^]]*\] (SUCCESS|FAILURE) .*\.log' "$work/build.log" | sort -t'[' -k3 -r | head -12 | cut -c1-150 || true
echo "BENCH rc=$rc total_seconds=$(($(date +%s) - begin))"
[ "$rc" = 0 ] || { grep -B2 -A60 'FAILURE' "$work/build.log" | head -120; exit "$rc"; }
