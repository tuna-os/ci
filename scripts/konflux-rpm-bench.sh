#!/usr/bin/env bash
# Build Utah packages many at once on one machine, the way Konflux's build-rpm
# task does, and report packages per hour and what the machine ran out of.
# It publishes nothing.
#
#   konflux-rpm-bench.sh <workdir> <disk|ram> <parallel> <package>...
#
# disk: mock's build folders are on <workdir>; ram: they are in memory.
# Needs docker or podman as root. ENGINE picks one.
set -euo pipefail
umask 022 # the build user in the container reads what root creates

work=$(realpath "$1") mode=$2 parallel=$3
shift 3
case "$mode" in disk | ram) ;; *) echo "mode must be disk or ram" >&2; exit 2 ;; esac
[ "$#" -gt 0 ] || { echo "no packages" >&2; exit 2; }

export ENGINE=${ENGINE:-docker}
# The commit and images Konflux built with on 2026-12-22, so that times compare.
UTAH_COMMIT=${UTAH_COMMIT:-0a7d3facd40b941095848988314dddf55fb8c30a}
export TOOLS_IMAGE=ghcr.io/projectbluefin/utah-konflux-tools@sha256:e8063b91ed512c8b40153bb3df4153acfbbc4955ef3de307b89bf3ecb2332f32
FACTORY_IMAGE=ghcr.io/projectbluefin/utah-packages@sha256:6bfeed8dfc89da47de464408233ef0ebaa79bc40dadf9a2ec96931b28329c5e0
export WORK=$work MODE=$mode

setup_start=$(date +%s)
mkdir -p "$work"/{src,containers,jobs,out}
if [ ! -d "$work/src/.git" ]; then
  git init -q "$work/src"
  git -C "$work/src" fetch -q --depth 1 https://github.com/projectbluefin/utah-packages "$UTAH_COMMIT"
  git -C "$work/src" checkout -q FETCH_HEAD
fi
"$ENGINE" pull -q "$TOOLS_IMAGE" &
pull=$!
if [ ! -f "$work/factory/repodata/repomd.xml" ]; then
  "$ENGINE" pull -q "$FACTORY_IMAGE"
  c=$("$ENGINE" create "$FACTORY_IMAGE" /bin/true)
  "$ENGINE" cp "$c:/repository" "$work/factory"
  "$ENGINE" rm "$c" >/dev/null
fi
wait "$pull"
echo "BENCH setup_seconds=$(($(date +%s) - setup_start))"

build_one() {
  local p=$1 job=$WORK/jobs/$1 start rc=0 mock
  start=$(date +%s)
  rm -rf "$job"
  mkdir -p "$job/work"/{sources,reports,result,prior,cache} "$job/mock"
  if [ "$MODE" = ram ]; then
    mock=(--tmpfs "/var/lib/mock:rw,exec,suid,dev,mode=2775,size=24g")
  else
    mock=(-v "$job/mock:/var/lib/mock")
  fi
  # The limits of the Konflux task's build step.
  # shellcheck disable=SC2016 # the container expands it
  "$ENGINE" run --rm --privileged --cpus 8 --memory 32g \
    -e PACKAGE="$p" -v "$job/work:/work" -v "$WORK/factory:/work/factory:ro" \
    -v "$WORK/src:/src:ro" -v "$WORK/src/packages:/packages:ro" \
    -v "$WORK/src/config:/repos:ro" -v "$WORK/src/tools:/tools:ro" \
    -v "$WORK/containers:/var/lib/containers" "${mock[@]}" -w /src \
    "$TOOLS_IMAGE" bash -euc '
      DIST_BUMP=$(python3 tools/dist_bump.py "$PACKAGE")
      BOOTSTRAP_IMAGE=$(tr -d "[:space:]" < config/buildroot-image)
      BUILDROOT_ICU77=$(python3 -c "import json,sys
e=[p for p in json.load(open(\"config/upstream-sources.json\")).get(\"packages\",[]) if p.get(\"name\")==sys.argv[1]]
print(str(bool(e and e[0].get(\"buildroot_icu77\"))).lower())" "$PACKAGE")
      export DIST_BUMP BOOTSTRAP_IMAGE BUILDROOT_ICU77 FACTORY_REPO=file:///work/factory
      s=$(date +%s)
      python3 tools/source_pipeline.py "$PACKAGE" --output /work/sources --report-dir /work/reports
      f=$(date +%s); echo "PHASE fetch $((f - s))"
      bash /tools/hermetic_build.sh lock
      l=$(date +%s); echo "PHASE lock $((l - f))"
      bash /tools/hermetic_build.sh build
      echo "PHASE build $(($(date +%s) - l))"
    ' > "$WORK/out/$p.log" 2>&1 || rc=$?
  echo "BENCH package=$p rc=$rc seconds=$(($(date +%s) - start)) $(sed -n 's/^PHASE \([a-z]*\) /\1=/p' "$WORK/out/$p.log" | tr '\n' ' ')retries=$(grep -c ' retry::' "$WORK/out/$p.log" || true)"
  # Why it failed or needed another try.
  [ "$rc" -eq 0 ] || tail -40 "$WORK/out/$p.log" | sed "s/^/$p: /"
  grep -E -B3 ' retry::' "$WORK/out/$p.log" | cut -c1-300 | sed "s/^/$p: /" || true
  rm -rf "$job"
}
export -f build_one

# Every 5 seconds: CPU busy share, and the share of time some / all tasks waited
# for the disk (the kernel's own pressure numbers), and memory in use.
sample() {
  local a b
  while sleep 5; do
    a=$(awk '/^some/{split($5,x,"=");print x[2]}' /proc/pressure/io)
    b=$(awk '/^full/{split($5,x,"=");print x[2]}' /proc/pressure/io)
    echo "$(awk '/^cpu /{print $2+$3+$4+$7+$8,$2+$3+$4+$5+$6+$7+$8}' /proc/stat) $a $b $(awk '/^MemTotal/{t=$2}/^MemAvailable/{print int((t-$2)/1048576)}' /proc/meminfo)"
  done
}
sample > "$work/samples" &
sampler=$!
trap 'kill "$sampler" 2>/dev/null || true' EXIT

start=$(date +%s)
# shellcheck disable=SC2016 # the inner bash expands it
printf '%s\n' "$@" | xargs -P "$parallel" -I{} bash -c 'build_one "$1"' _ {} | tee "$work/results"
took=$(($(date +%s) - start))
kill "$sampler" 2>/dev/null || true
ok=$(grep -c ' rc=0 ' "$work/results" || true)
echo "BENCH total mode=$mode parallel=$parallel cpus=$(nproc) ok=$ok of=$# seconds=$took per_hour=$((ok * 3600 / took))"
awk 'NR==1{b=$1;t=$2;s=$3;f=$4} {if($5>m)m=$5} END{if(NR>1){d=$2-t; w=(NR-1)*5e6; printf "BENCH machine cpu_busy_pct=%d io_some_pct=%d io_full_pct=%d mem_max_gib=%d\n",($1-b)*100/d,($3-s)*100/w,($4-f)*100/w,m}}' "$work/samples"
[ "$ok" -eq "$#" ]
