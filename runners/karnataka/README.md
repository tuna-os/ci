# karnataka ARC scale sets (revival, ci#93)

Repo-side manifests to revive the existing `tuna-ci-24.04` and
`tuna-ci-26.04` scale sets (decision:
[0002](../../docs/decisions/0002-arc-revive-vs-rebuild.md); sizing:
[drain plan](../../docs/self-hosted-drain-plan.md)). **Staged, not
applied.** Nothing here touches the host or cluster until an operator
runs the steps below.

Only trusted-tier work runs on these scale sets. Fork-PR code never
runs on karnataka containers; the workflow-level fork check in
`runs-on` is the real boundary. Runners are ephemeral, in unprivileged
kubernetes container mode, with GitHub App auth.

Files: `values-tuna-ci-24.04.yaml` (max 8), `values-tuna-ci-26.04.yaml`
(max 4), `resourcequota.yaml` (26 CPU / 64Gi requests + LimitRange),
`tests/` (`python3 -m pytest runners/karnataka/tests`).

## Gate (all must be checked before applying)

- [ ] Disk-reclaim decision recorded by the disk owner (James). This
      repo does not propose what to remove.
- [ ] Scratch below 70%:
      `df --output=pcent /var/lib/tuna-ci-scratch | tail -1` must print
      `69%` or lower. Also check `df -h /var` has headroom so the
      listeners are no longer Pending under DiskPressure.
- [ ] #1 baseline running ([measurement.md](../../docs/measurement.md)).

## Before applying: confirm

- Runner image digest. The values pin
  `ghcr.io/actions/actions-runner@sha256:c42d2486...e84f` (resolved
  2026-12-17). If it is stale, replace it with a confirmed digest; a
  `@sha256:REPLACE_BEFORE_APPLY` placeholder is accepted by the test but
  must never be applied.
- Namespace `tuna-ci-karnataka` in `resourcequota.yaml` matches the
  ARC release namespace; the existing GitHub App secret
  `tuna-ci-github` exists in it; the `tuna-ci-scratch` StorageClass
  maps to `/var/lib/tuna-ci-scratch`, not root. Adjust names to match
  what exists on the cluster.

## Apply order

1. Quota first: `kubectl apply -f resourcequota.yaml`
2. For each existing scale set (release names as installed):
   `helm upgrade <release> -n tuna-ci-karnataka
   oci://ghcr.io/actions/actions-runner-controller-charts/gha-runner-scale-set
   -f values-tuna-ci-24.04.yaml` (then `-26.04`). Pin `--version` to the
   installed chart version.
3. Smoke: run a trivial trusted workflow with `runs-on: tuna-ci-24.04`
   and another with `runs-on: tuna-ci-26.04`; both must go green and
   the runner pods must disappear afterwards.
4. Record results in [measurement.md](../../docs/measurement.md).

## Rollback

`helm upgrade <release> ... --set maxRunners=0` (or
`helm rollback <release>`), then `kubectl delete -f resourcequota.yaml`
if the quota itself is the problem. Set tuna-desktop `CI_RUNNERS=hosted`
to route work back immediately.
