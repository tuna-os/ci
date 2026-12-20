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

## zot mirror + staging (ci#14)

Manifests: `zot.yaml`, `warm.yaml`, `sync.yaml`, `sync-staging.sh`,
`../k3s-registries.yaml`, `../registries.conf.d/mirror.conf`. Design and
"staging is not published" rules: [docs/bihar-zot-staging.md](../../../docs/bihar-zot-staging.md).
Nothing is applied yet; a person runs these steps on the cluster.

### Apply order

Each step lists its prerequisites and its rollback. Do them in order and
check each before the next.

1. **zot mirror + staging** (`kubectl apply -f zot.yaml`, namespace `tuna-ci-cache`).
   - Prereqs: secrets `zot-staging-htpasswd` (users `build`, `sync`) and
     `zot-staging-tls` in `tuna-ci-cache`; check the docker.io rewrite and the
     zot sync schema against the deployed zot version.
   - Check: `kubectl -n tuna-ci-cache rollout status deploy/zot-mirror deploy/zot-staging`.
   - Rollback: `kubectl delete -f zot.yaml`. This also deletes the data PVCs
     (cache only; staging data not yet synced is lost, so first confirm
     `pending/` in the records PVC is empty).
2. **k3s registries.yaml** (node-level; needs step 1 serving on NodePort 30500).
   - Install `../k3s-registries.yaml` as `/etc/rancher/k3s/registries.yaml`,
     then `systemctl restart k3s` (brief API/pod disruption on the single node;
     do it when no jobs run: slots at maxRunners 0).
   - Rollback: remove `/etc/rancher/k3s/registries.yaml`, `systemctl restart k3s`.
     containerd also falls back to upstream when the endpoint is down.
3. **Runner image with `mirror.conf`.**
   - Prereq: rebuild and publish `ci-runner-bihar` (workflow `runner-bihar-image.yml`
     on main) so the image carries `registries.conf.d/mirror.conf`; roll the
     scale sets onto the new stamp/digest. The scale-set values
     (`../values.yaml`, `values-slot-*.yaml`) use a `localhost/` image with
     `imagePullPolicy: Never`, so the new stamp must be built and imported on
     bihar per [docs/bihar-baked-runner.md](../../../docs/bihar-baked-runner.md);
     the GHCR image only provides the digest for step 5 (unless you switch the
     values to the GHCR digest with `IfNotPresent`).
   - Rollback: roll back to the previous image digest. `mirror.conf` already
     falls back to upstream, so a down zot never fails a pull.
4. **Warming CronJob** (`kubectl apply -f warm.yaml`, `tuna-ci-cache`).
   - Prereq: steps 1 and 3 done; review the digest-pinned base list.
   - Rollback: `kubectl delete -f warm.yaml` (cached layers stay until zot GC).
5. **Staging sync** (`kubectl apply -f sync.yaml`, namespace `tuna-ci-bihar`).
   - Prereqs: secrets in `tuna-ci-bihar`: `zot-staging-ca` (key `ca.crt`),
     `staging-sync-creds`, `ghcr-sync-token`, `sync-alert`; replace
     `REPLACE_WITH_DIGEST` in `sync.yaml` (sync image) with the published
     `ci-runner-bihar` digest; build jobs must write the record file
     (build-repo change, separate).
   - Rollback: `sync.yaml` also defines the `staging-records` PVC, so
     `kubectl delete -f sync.yaml` deletes it. First stop the job:
     `kubectl -n tuna-ci-bihar delete cronjob staging-sync`; check that no
     `pending/*.json` remain (drain or keep them), then run
     `kubectl delete -f sync.yaml`. Release workflows that need GHCR
     keep a direct push, so rollback loses no published image.

### Measurement protocol (acceptance, not yet run)

Record results in [docs/measurement.md](../../../docs/measurement.md)
("ci#14 bihar zot mirror + staging"). Baselines are taken before step 2.

- **Repeated base pull served locally:** pull the same base twice from a
  runner (`podman pull ghcr.io/...@sha256:...`, `podman rmi` between). Expect
  zot-mirror access log lines for the second pull served from cache, e.g.
  `kubectl -n tuna-ci-cache logs deploy/zot-mirror | grep <digest>`, and no
  upstream fetch for it.
- **Bytes/job before/after:** per-job pod network receive/transmit
  (node/cAdvisor counters or `/proc/net/dev` in the job-started/finished hooks),
  n>=8 jobs per lane, same workflow before and after steps 1-3.
- **Push wall time:** the build job's push step wall with staging versus a
  direct GHCR push of the same image, n>=8 each; also record the later async
  sync duration from the sync job log.
- **zstd vs gzip:** push the same image with each compression, compare total
  layer bytes (`skopeo inspect --raw`) and the changed-layers-only sync bytes.
- **Link-failed jobs per month:** count jobs failing at the link/push step on
  bihar per calendar month (target zero), from run logs; compare to the month before.
