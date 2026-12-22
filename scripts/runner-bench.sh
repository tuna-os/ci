#!/usr/bin/env bash
# The same small workload on any runner: hosted, AWS or a Konflux pod.
# Runs as root inside the Fedora image pinned in runner-bench.yml, so the
# compiler and tools match everywhere. Prints one "BENCH {json}" line.
# Which jobs belong where: docs/decisions/0007-runner-groups.md.
set -euo pipefail
kernel=linux-6.12
sum=b1a2562be56e42afb3f8489d4c2a7ac472ac23098f1ef1c1e40da601f54625eb
work=${BENCH_DIR:-/bench}
label=${BENCH_LABEL:?set BENCH_LABEL to the runner name}
mkdir -p "$work" && cd "$work"

now() { date +%s.%N; }
since() { awk -v a="$1" -v b="$(now)" 'BEGIN { printf "%.1f", b - a }'; }

# A pod sees every core of its node; the cgroup says how many it may use.
cores=$(nproc)
if read -r quota period < /sys/fs/cgroup/cpu.max 2>/dev/null && [ "$quota" != max ]; then
  allowed=$(( (quota + period - 1) / period ))
  [ "$allowed" -lt "$cores" ] && cores=$allowed
fi

t=$(now)
dnf -qy install gcc make flex bison bc elfutils-libelf-devel openssl-devel \
  perl-interpreter diffutils findutils xz tar fio jq >&2
install=$(since "$t")

t=$(now)
curl -fsSL --retry 3 --max-time 600 -o src.tar.xz \
  "https://cdn.kernel.org/pub/linux/kernel/v6.x/$kernel.tar.xz"
download=$(since "$t")
echo "$sum  src.tar.xz" | sha256sum --check --quiet -

t=$(now); xz -T1 -dc src.tar.xz > src.tar; one_core=$(since "$t")
t=$(now); tar -xf src.tar; untar=$(since "$t")

cd "$kernel"
make -s tinyconfig >&2
t=$(now); make -s -j"$cores" vmlinux >&2; compile=$(since "$t")
cd ..

fsync_iops=$(fio --name=f --filename=f.dat --size=256m --rw=randwrite --bs=4k \
  --fsync=1 --runtime=15 --time_based --output-format=json | jq '.jobs[0].write.iops | floor')
write_mb=$(fio --name=w --filename=w.dat --size=4g --rw=write --bs=1m \
  --end_fsync=1 --output-format=json | jq '.jobs[0].write.bw / 1024 | floor')

kvm=no
if [ -e /dev/kvm ] && (: <> /dev/kvm) 2>/dev/null; then kvm=yes; fi

jq -nc --arg label "$label" --arg arch "$(uname -m)" \
  --arg cpu "$(awk -F': ' '/model name/ { print $2; exit }' /proc/cpuinfo)" \
  --arg kvm "$kvm" --arg load "$(cut -d' ' -f1 /proc/loadavg)" \
  --argjson cores "$cores" --argjson install_s "$install" \
  --argjson mem_gb "$(awk '/MemTotal/ { printf "%d", $2 / 1048576 }' /proc/meminfo)" \
  --argjson disk_free_gb "$(df -BG --output=avail . | tail -1 | tr -dc 0-9)" \
  --argjson download_s "$download" --argjson one_core_s "$one_core" \
  --argjson untar_s "$untar" --argjson compile_s "$compile" \
  --argjson fsync_iops "$fsync_iops" --argjson write_mb_s "$write_mb" \
  '$ARGS.named' | sed 's/^/BENCH /'
