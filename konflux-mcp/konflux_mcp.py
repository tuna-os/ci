#!/usr/bin/env python3
"""Konflux status MCP server (stdio + streamable HTTP), stdlib only.

Data sources, in order:
1. KONFLUX_STATUS_FILE: JSON snapshot (fixture / CronJob-published).
2. In-cluster k8s API via ServiceAccount token (read-only RBAC).
3. kubectl subprocess (local dev on a host with kubeconfig).

Snapshot schema: {"generated_at": iso, "pipelineruns": [{"name","component",
"reason": Succeeded|Failed|Running|Pending|..., "cause", "started_at",
"finished_at"}], "cache": {"zot_tags": int, "hit_smoke": str}}
"""
import json, os, subprocess, sys, urllib.request, ssl
from collections import Counter
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

NS = os.environ.get("KONFLUX_NAMESPACE", "default-tenant")

def load_snapshot():
    f = os.environ.get("KONFLUX_STATUS_FILE")
    if f:
        return json.load(open(f))
    token_path = "/var/run/secrets/kubernetes.io/serviceaccount/token"
    if os.path.exists(token_path):
        host = os.environ.get("KUBERNETES_SERVICE_HOST", "kubernetes.default.svc")
        port = os.environ.get("KUBERNETES_SERVICE_PORT", "443")
        url = f"https://{host}:{port}/apis/tekton.dev/v1/namespaces/{NS}/pipelineruns?limit=1000"
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + open(token_path).read()})
        ctx = ssl.create_default_context(cafile="/var/run/secrets/kubernetes.io/serviceaccount/ca.crt")
        raw = json.load(urllib.request.urlopen(req, context=ctx, timeout=30))
        return normalize(raw)
    out = subprocess.run(["kubectl", "-n", NS, "get", "pipelineruns", "-o", "json"],
                         capture_output=True, text=True, timeout=60, check=True)
    return normalize(json.loads(out.stdout))

def normalize(raw):
    runs = []
    for i in raw.get("items", []):
        cond = ((i.get("status") or {}).get("conditions") or [{}])[0]
        labels = (i.get("metadata") or {}).get("labels") or {}
        runs.append({
            "name": i["metadata"]["name"],
            "component": labels.get("appstudio.openshift.io/component") or labels.get("component") or i["metadata"]["name"],
            "reason": cond.get("reason", "Unknown"),
            "cause": cond.get("message", ""),
            "started_at": (i.get("status") or {}).get("startTime"),
            "finished_at": (i.get("status") or {}).get("completionTime"),
        })
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "pipelineruns": runs, "cache": {}}

def parse(ts):
    try: return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except Exception: return None

def status(snap):
    runs = snap["pipelineruns"]; c = Counter(r["reason"] for r in runs)
    now = datetime.now(timezone.utc)
    done_1h = sum(1 for r in runs if (t := parse(r.get("finished_at") or "")) and now - t < timedelta(hours=1))
    remaining = c.get("Running", 0) + c.get("Pending", 0) + c.get("PipelineRunPending", 0)
    eta_h = round(remaining / done_1h, 1) if done_1h else None
    return {"generated_at": snap.get("generated_at"), "total": len(runs),
            "succeeded": c.get("Succeeded", 0), "failed": c.get("Failed", 0),
            "running": c.get("Running", 0), "pending": remaining - c.get("Running", 0),
            "other": {k: v for k, v in c.items() if k not in ("Succeeded", "Failed", "Running", "Pending", "PipelineRunPending")},
            "completions_last_hour": done_1h, "eta_hours": eta_h}

def failures(snap):
    groups = Counter()
    for r in snap["pipelineruns"]:
        if r["reason"] != "Failed": continue
        cause = (r.get("cause") or "").lower()
        key = ("disk-pressure" if "disk" in cause or "evict" in cause else
               "node-pressure/exit-255" if "255" in cause or "unknown" in cause else
               "fetch/clone" if "fetch" in cause or "clone" in cause else
               "build/spec" if "build" in cause else "other")
        groups[key] += 1
    return {"failed": sum(groups.values()), "by_cause": dict(groups.most_common()),
            "components": sorted({r["component"] for r in snap["pipelineruns"] if r["reason"] == "Failed"})[:100]}

def cache(snap):
    c = snap.get("cache") or {}
    return {"zot_tags": c.get("zot_tags"), "hit_smoke": c.get("hit_smoke", "unknown"),
            "note": "publish verified when zot_tags grows; hit smoke after cohort drain"}

def component(snap, name):
    runs = [r for r in snap["pipelineruns"] if name.lower() in r["component"].lower()]
    return {"component": name, "runs": len(runs), "by_reason": dict(Counter(r["reason"] for r in runs)),
            "latest": sorted(runs, key=lambda r: r.get("started_at") or "")[-5:]}

TOOLS = [
    {"name": "konflux_status", "description": "Cohort succeeded/failed/running/pending, throughput, ETA",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "konflux_failures", "description": "Failed PipelineRuns grouped by cause",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "konflux_cache", "description": "Local zot cache tags and cache-hit smoke state",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "konflux_component", "description": "Status for one component by name substring",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
]

def call_tool(name, args):
    snap = load_snapshot()
    if name == "konflux_status": return status(snap)
    if name == "konflux_failures": return failures(snap)
    if name == "konflux_cache": return cache(snap)
    if name == "konflux_component": return component(snap, args.get("name", ""))
    raise ValueError(f"unknown tool {name}")

def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
            "serverInfo": {"name": "konflux-mcp", "version": "0.1.0"}}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        p = msg.get("params") or {}
        try:
            result = call_tool(p.get("name"), p.get("arguments") or {})
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": json.dumps(result, indent=2)}],
                "structuredContent": result}}
        except Exception as e:
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": f"error: {e}"}], "isError": True}}
    if mid is None: return None
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        resp = handle(json.loads(body or b"{}"))
        data = json.dumps(resp).encode() if resp else b""
        self.send_response(200 if resp else 202)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers()
        self.wfile.write(data)
    def log_message(self, *a): pass

if __name__ == "__main__":
    if "--http" in sys.argv:
        port = int(os.environ.get("PORT", "8765"))
        HTTPServer(("0.0.0.0", port), Handler).serve_forever()
    else:
        for line in sys.stdin:
            if line.strip():
                resp = handle(json.loads(line))
                if resp: print(json.dumps(resp), flush=True)
