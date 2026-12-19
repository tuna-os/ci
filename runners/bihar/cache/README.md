# bihar cache phase 1 (ci#13)

Local-only, per-slot caches for the bihar ARC runners. Design:
[docs/local-cache-bihar.md](../../../docs/local-cache-bihar.md) (§1, §7 and
the 2026-12-18 decision). **These files are reviewed manifests; nothing
here is applied by CI.** A person applies them on the cluster.

**Fork PRs never run here.** Self-hosted bihar is trusted work only;
runners stay ephemeral. No credentials or `_work` are mounted from a PVC.

| File | What |
|---|---|
| `tool-cache-pvcs.yaml` | `tuna-ci-toolcache-1..4`, 120Gi each; family subdirs `gradle cargo sccache xdg apt dnf zypper pacman apk nix` under `/cache` |
| `values-slot-template.yaml`, `values-slot-{1..4}.yaml` | one scale set per slot (`tuna-ci-bihar-N`, maxRunners 1, label `tuna-ci-bihar`), `/cache` + per-slot graphroot at `/var/lib/containers` |
| `prune-cronjob.yaml` | weekly per-slot prune, two CronJobs per slot (tool caches by age/size; podman/buildah prune keeping pinned bases) |
| `disk-alert-cronjob.yaml` | hourly check: WARN 70/80%, FAIL at 90% |

Budget: 4x120Gi + 4x150Gi (`../graphroot-pvcs.yaml`) = 1080Gi ≈ 1.16 TB,
under the 1.2 TB ceiling. local-path does not enforce sizes; prune + alert
are the interim control (they detect, not prevent).

Cache dirs are set by env (`GRADLE_USER_HOME`, `CARGO_HOME`, `SCCACHE_DIR`,
`XDG_CACHE_HOME`, all under `/cache`). Package-manager caches are pointed by
config, never by mounting over `/var` (bootc `/var` is cleaned): the build
must pass e.g. `dnf --setopt=cachedir=$CI_DNF_CACHEDIR`. Wiring that into
the tunaOS build scripts is a follow-up (pilot: dnf, yellowfin).

## Apply order

1. `kubectl apply -f ../graphroot-pvcs.yaml -f tool-cache-pvcs.yaml` (ARC namespace).
2. `kubectl apply -f prune-cronjob.yaml -f disk-alert-cronjob.yaml` (replace `REPLACE_STAMP` with the baked image stamp first).
3. Scale the existing single scale set to 0: `helm upgrade tuna-ci-bihar ... --set maxRunners=0`.
4. For N in 1..4: `helm install tuna-ci-bihar-N <chart> -f values-slot-N.yaml` (stamp replaced).
5. Check the disk alert Job passes, then run the measurements below.

## Rollback

`helm rollback` (or `helm uninstall`) each `tuna-ci-bihar-N` and restore
`../values.yaml`. Delete PVCs only **after** the scale sets are at 0 and
no runner pod mounts them (`kubectl delete pvc tuna-ci-toolcache-N tuna-ci-graphroot-N`).
At 90% disk: `helm upgrade ... --set maxRunners=0` per slot (manual, never automatic).

## Measurement protocol (acceptance, not yet run)

Record in [docs/measurement.md](../../../docs/measurement.md):

- cache hit rate and job wall, before/after, on tuna-mail and spindle lanes, n>=8 each;
- 4-way concurrent-writer validation (4 simultaneous jobs, each slot writing only its own claim, no corruption);
- warm pull time share <10% of job wall;
- yellowfin kde vs the hosted 48m05s baseline.

Offline check (needs PyYAML: `pip install -r tests/requirements.txt`; skipped otherwise): `python3 -m pytest tests/test_bihar_cache_manifests.py`.
