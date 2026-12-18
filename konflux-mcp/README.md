# konflux-mcp

Tiny MCP server (Python stdlib only, no deps) so agents can track Konflux
without SSH/kubectl. Requested by James 2026-12-18.

Tools: `konflux_status` (succeeded/failed/running/pending, completions/hr,
ETA), `konflux_failures` (grouped by cause), `konflux_cache` (zot tags,
hit-smoke state), `konflux_component(name)`.

## Run
- stdio: `python3 konflux_mcp.py` (uses kubectl, or `KONFLUX_STATUS_FILE=snapshot.json`)
- HTTP: `python3 konflux_mcp.py --http` (PORT, default 8765; streamable-HTTP JSON-RPC POST)
- Test: `python3 tests/test_mcp.py` (fixture data)

## Deploy on karnataka (main agent, SSH)
```bash
cd konflux-mcp
sudo podman build -t localhost/konflux-mcp:latest .
sudo podman save localhost/konflux-mcp:latest | sudo k3s ctr -n k8s.io images import -
sudo k3s kubectl apply -f manifests/konflux-mcp.yaml
sudo k3s kubectl -n default-tenant rollout status deploy/konflux-mcp
# smoke from cluster: POST tools/call konflux_status to konflux-mcp.default-tenant:8765
```
Read-only RBAC: get/list PipelineRuns in default-tenant only. No secrets in
git; SA token projected by k8s. Exposure: ClusterIP only — reach via
tailnet/port-forward or front with existing home-proxy pattern; do not
publish unauthenticated.

Cache fields come from snapshot `cache{}` when a publisher provides them;
in-cluster mode reports hit_smoke=unknown until zot tag listing is wired
(phase 2: read zot /v2/_catalog from inside cluster).

## Life Hub agent-docs snippet (AGENTS.md)
> Konflux status: use the konflux-mcp tools (`konflux_status`,
> `konflux_failures`, `konflux_cache`, `konflux_component`) instead of
> SSH/kubectl. Lead reports with working/cache verdicts, tallies after.
