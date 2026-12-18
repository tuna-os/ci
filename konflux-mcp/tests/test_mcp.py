import json, os, subprocess, sys
env = {**os.environ, "KONFLUX_STATUS_FILE": os.path.join(os.path.dirname(__file__), "fixture.json")}
msgs = [
 {"jsonrpc":"2.0","id":1,"method":"initialize","params":{}},
 {"jsonrpc":"2.0","id":2,"method":"tools/list"},
 {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"konflux_status","arguments":{}}},
 {"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"konflux_failures","arguments":{}}},
 {"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"konflux_cache","arguments":{}}},
 {"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"konflux_component","arguments":{"name":"gnome"}}},
]
inp = "\n".join(json.dumps(m) for m in msgs)
out = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "..", "konflux_mcp.py")],
                     input=inp, capture_output=True, text=True, env=env, check=True).stdout
resp = [json.loads(l) for l in out.splitlines()]
assert resp[1]["result"]["tools"][0]["name"] == "konflux_status"
s = resp[2]["result"]["structuredContent"]; assert s["succeeded"] == 1 and s["failed"] == 2 and s["running"] == 1, s
f = resp[3]["result"]["structuredContent"]; assert f["by_cause"]["disk-pressure"] == 1 and f["by_cause"]["build/spec"] == 1, f
assert resp[4]["result"]["structuredContent"]["zot_tags"] == 284
assert resp[5]["result"]["structuredContent"]["runs"] == 1
print("OK")
