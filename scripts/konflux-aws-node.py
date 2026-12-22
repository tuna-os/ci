#!/usr/bin/env python3
"""Borrow an AWS machine for Konflux while many Utah packages wait. Decision 0008.

Runs every 2 minutes on karnataka (aws/konflux-node/*.timer). Each run looks at
the cluster and takes at most one step:

  start   MIN_PENDING builds wait and there is no machine: make a Tailscale key
          and a cluster token, store them as secrets of the environment
          konflux-aws, and start .github/workflows/konflux-aws-node.yml.
  open    the machine is Ready: create ClusterQueue konflux-aws. The builds'
          own queue borrows its slots, so Kueue sends builds there.
  close   nothing waits, or the machine is in its last hour: delete the queue.
          Builds on the machine finish; no new ones come.
  remove  the machine is gone: delete the queue and the node object, so that
          Kubernetes gives its builds up. They need a new run.

It only acts while the variable KONFLUX_OVERFLOW_RUNNER of tuna-os/ci is
runs-on. The spend guard deletes that variable at the credit limit. The machine
ends itself after 15 idle minutes, and GitHub ends it after 4 hours.

Usage: konflux-aws-node.py [--dry-run] [--status]
Needs gh and kubectl, and ~/.config/konflux-aws-node.json (mode 0600):
  {"ts_client_id": ..., "ts_client_secret": ..., "k3s_server": "https://..."}
Stdlib only.
"""
import argparse, datetime as dt, json, os, pathlib, subprocess, sys
import urllib.parse, urllib.request

HOME = pathlib.Path.home()
CONFIG = HOME / ".config/konflux-aws-node.json"
STATE = HOME / ".local/state/konflux-aws-node.json"
REPO, WORKFLOW, ENVIRONMENT = "tuna-os/ci", "konflux-aws-node.yml", "konflux-aws"
NODE, QUEUE, TAG = "aws-utah", "konflux-aws", "tag:utah-builder"
SLOTS = 16            # builds at once on 16 vCPUs; 24 were no faster
MIN_PENDING = 60      # less than this bihar finishes in about 90 minutes
LAST_START = 170      # minutes after which a build may not end before the 240
START_GRACE = 25      # minutes for the machine to become Ready
MAX_STARTS = 3        # a day, so that a machine that never works stays cheap


def run(*command, data=None):
    return subprocess.run(command, check=True, text=True, input=data, capture_output=True).stdout


def kube(*args, data=None):
    return run("kubectl", *args, data=data)


def minutes(then, now):
    return (now - dt.datetime.fromisoformat(then.replace("Z", "+00:00"))).total_seconds() / 60


def decide(pending, node, queue, state, enabled, now):
    """The one step to take. node: None, or {"ready": bool, "age": minutes}."""
    started = state.get("started")
    waiting_for_it = started and minutes(started, now) < START_GRACE and not state.get("seen")
    if node and not node["ready"]:
        # A new node is not Ready for its first minute or two.
        return "wait" if node["age"] < 5 else "remove"
    if node:
        if not enabled or pending == 0 or node["age"] >= LAST_START:
            return "close" if queue else "wait"
        return "wait" if queue else "open"
    if queue:
        return "remove"
    if not enabled or waiting_for_it or pending < MIN_PENDING:
        return "wait"
    today = [s for s in state.get("starts", []) if minutes(s, now) < 24 * 60]
    return "wait" if len(today) >= MAX_STARTS else "start"


def look():
    queue = json.loads(kube("get", "clusterqueue", "konflux", "-o", "json"))
    nodes = json.loads(kube("get", "nodes", "-o", "json"))["items"]
    now, node = dt.datetime.now(dt.timezone.utc), None
    for n in nodes:
        if n["metadata"]["name"] == NODE:
            ready = any(c["type"] == "Ready" and c["status"] == "True" for c in n["status"].get("conditions", []))
            node = {"ready": ready, "age": minutes(n["metadata"]["creationTimestamp"], now)}
    lender = kube("get", "clusterqueue", QUEUE, "--ignore-not-found", "-o", "name").strip()
    return queue["status"].get("pendingWorkloads", 0), node, bool(lender), now


def switched_on():
    variables = json.loads(run("gh", "variable", "list", "-R", REPO, "--json", "name,value"))
    return any(v["name"] == "KONFLUX_OVERFLOW_RUNNER" and v["value"] == "runs-on" for v in variables)


def busy():
    runs = json.loads(run("gh", "run", "list", "-R", REPO, "--workflow", WORKFLOW, "-L", "5", "--json", "status"))
    return any(r["status"] != "completed" for r in runs)


def post(url, token=None, form=None, body=None):
    data = urllib.parse.urlencode(form).encode() if form else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=30) as reply:
        return json.load(reply)


def tailscale_key(config):
    """A key for one machine, for an hour. The machine leaves the network when it goes offline."""
    api = "https://api.tailscale.com/api/v2"
    token = post(f"{api}/oauth/token", form={"client_id": config["ts_client_id"],
                                             "client_secret": config["ts_client_secret"]})["access_token"]
    create = {"reusable": False, "ephemeral": True, "preauthorized": True, "tags": [TAG]}
    return post(f"{api}/tailnet/-/keys", token=token, body={
        "capabilities": {"devices": {"create": create}}, "expirySeconds": 3600,
        "description": "konflux aws node"})["key"]


def start(config):
    if busy():
        return False
    kubeconfig = os.environ.get("KUBECONFIG", str(HOME / ".kube/config"))
    # k3s otherwise reads the server's own config, which only root may.
    secrets = {
        "TS_AUTHKEY": tailscale_key(config),
        "K3S_JOIN": run("env", "K3S_CONFIG_FILE=/dev/null", "k3s", "token", "create", "--kubeconfig", kubeconfig,
                        "--ttl", "1h", "--description", "konflux aws node").strip().splitlines()[-1],
        "K3S_SERVER": config["k3s_server"],
    }
    for name, value in secrets.items():  # on stdin: arguments show in ps
        run("gh", "secret", "set", name, "-R", REPO, "--env", ENVIRONMENT, data=value)
    run("gh", "workflow", "run", WORKFLOW, "-R", REPO, "--ref", "main")
    return True


def lender():
    return json.dumps({
        "apiVersion": "kueue.x-k8s.io/v1beta2", "kind": "ClusterQueue", "metadata": {"name": QUEUE},
        "spec": {"cohortName": "konflux", "namespaceSelector": {}, "resourceGroups": [{
            "coveredResources": ["konflux-utah-packages"],
            "flavors": [{"name": "node-aws", "resources": [
                {"name": "konflux-utah-packages", "nominalQuota": SLOTS}]}]}]}})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    pending, node, queue, now = look()
    step = decide(pending, node, queue, state, switched_on(), now)
    print(json.dumps({"pending": pending, "node": node, "queue": queue, "step": step}))
    if args.dry_run or args.status:
        return 0
    if node and not state.get("seen"):
        state["seen"] = True
    if step == "start" and start(json.loads(CONFIG.read_text())):
        stamp = now.isoformat()
        recent = [s for s in state.get("starts", []) if minutes(s, now) < 24 * 60]
        state = {"started": stamp, "starts": [*recent, stamp]}
    elif step == "open":
        kube("create", "-f", "-", data=lender())
    elif step in ("close", "remove"):
        kube("delete", "clusterqueue", QUEUE, "--ignore-not-found", "--wait=false")
        if step == "remove":
            kube("delete", "node", NODE, "--ignore-not-found")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        # The command's arguments hold no secret: those go in on stdin.
        sys.exit(f"{' '.join(error.cmd[:4])} failed: {(error.stderr or '').strip()[:500]}")
