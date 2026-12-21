#!/usr/bin/env python3
"""Overflow router: send trusted PR jobs to bihar when GitHub-hosted queues.

One tick: measure how long GitHub-hosted Linux jobs wait for a runner and how
long the bihar scale set would take, decide, and write the decision to the
CI_OVERFLOW repository variable of each opted-in repository. Run it from a
timer every few minutes. docs/overflow-routing.md explains the variable and
how a repository opts in.

CI_OVERFLOW is `hosted`, or the current UTC hour (`2026-12-21T21`). Workflows
match that hour against the pull request's last push, so a value nobody
renews stops matching by itself: a dead router means hosted.

Any doubt means hosted: a failed or slow measurement, too few samples, an
unhealthy node or listener, or state older than stale_seconds.

Usage: scripts/overflow-router.py [--config FILE] [--state FILE] [--apply]
Without --apply it only prints what it would write (and still keeps state, so
repeated dry runs show the hysteresis). Prints one JSON line per tick.
Exit 1 if the measurement failed, 2 if a variable could not be written.
Needs `gh` and `kubectl`. Stdlib only.
"""
import argparse, datetime as dt, json, os, pathlib, re, statistics, subprocess, sys, time

VARIABLE = "CI_OVERFLOW"
HOSTED, CLUSTER = "hosted", "cluster"
LEASE = re.compile(r"\d{4}-\d\d-\d\dT\d\d")
ROOT = pathlib.Path(__file__).resolve().parent.parent
MAX_JOB_AGE = 6 * 3600  # an older queued job is a zombie, not a queue
NODE_LEASE_MAX_AGE = 90
PENDING_MAX_AGE = 120


class ProbeError(Exception):
    """A measurement failed; the answer is hosted."""


def run(cmd, timeout=30, stdin=None):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=stdin)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ProbeError(f"{cmd[0]}: {type(e).__name__}") from e
    if p.returncode:
        lines = p.stderr.strip().splitlines()
        raise ProbeError(f"{' '.join(cmd[:3])}: {lines[-1][-200:] if lines else p.returncode}")
    return p.stdout


def run_json(cmd):
    try:
        return json.loads(run(cmd))
    except ValueError as e:
        raise ProbeError(f"{' '.join(cmd[:3])}: not JSON") from e


def ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


# --- GitHub side -----------------------------------------------------------

def fetch_jobs(cfg):
    """Jobs of the active runs of the probe repositories, newest runs first."""
    left = run_json(["gh", "api", "rate_limit"])["resources"]["core"]["remaining"]
    if left < cfg["min_api_remaining"]:
        raise ProbeError(f"GitHub API budget low ({left} left)")
    per_repo = []
    for repo in cfg["probe_repos"]:
        ids = []
        for status in ("queued", "in_progress"):
            got = run_json(["gh", "api", f"repos/{repo}/actions/runs?status={status}&per_page=20"])
            ids += [(repo, r["id"]) for r in got["workflow_runs"]]
        per_repo.append(ids)
    # One run per repository in turn, so one busy repository cannot use the
    # whole call budget.
    turns = [ids[i] for i in range(max(map(len, per_repo), default=0))
             for ids in per_repo if i < len(ids)]
    jobs = []
    for repo, rid in turns[:cfg["max_job_calls"]]:
        jobs += run_json(["gh", "api", f"repos/{repo}/actions/runs/{rid}/jobs?per_page=100"])["jobs"]
    return jobs


def waits(jobs, labels, now, recent_seconds):
    """(waits, ages of jobs still queued) in seconds for jobs with a label."""
    labels, done, queued = set(labels), [], []
    for j in jobs:
        if not labels & set(j.get("labels") or []):
            continue
        created = ts(j["created_at"])
        if j["status"] == "queued":
            if now - created <= MAX_JOB_AGE:
                queued.append(max(0, now - created))
        elif j.get("started_at") and j.get("conclusion") != "skipped":
            started = ts(j["started_at"])
            if now - started <= recent_seconds:
                done.append(max(0, started - created))
    return done, queued


def hosted_wait(jobs, cfg, now):
    """Median over repositories of the median wait of their hosted jobs.

    None with samples from fewer than min_repos repositories. Per repository,
    because a queue for hosted runners holds up all of them, while legs held
    back by one workflow's `max-parallel` look queued to the API too: on
    2026-12-21 one 100-leg matrix read as 150 s while every other repository
    started in under 10 s.

    A job still queued counts with its age so far, but only once it has
    waited longer than a normal start; a fresh one says nothing yet.
    """
    by_repo = {}
    for j in jobs:
        by_repo.setdefault(j["run_url"].split("/actions/")[0], []).append(j)
    medians = []
    for group in by_repo.values():
        done, queued = waits(group, cfg["hosted_labels"], now, cfg["recent_minutes"] * 60)
        samples = done + [q for q in queued if q >= cfg["return_below_seconds"]]
        if samples:
            medians.append(statistics.median(samples))
    if len(medians) < cfg["min_repos"]:
        return None
    return statistics.median_low(medians)


# --- Cluster side ----------------------------------------------------------

def admission_refusal(kubectl, scale_set):
    """The error if the API server would refuse a runner pod, else None.

    A server-side dry run: nothing is created. Without it a scale set whose
    pods are all denied looks idle, and every job sent there hangs (found on
    2026-12-21, tuna-os/cluster#80).
    """
    pod = {"apiVersion": "v1", "kind": "Pod",
           "metadata": {"generateName": "overflow-router-dry-run-", "namespace": "tuna-ci"},
           "spec": scale_set["spec"]["template"]["spec"]}
    try:
        run(kubectl + ["create", "--dry-run=server", "-o", "name", "-f", "-"], stdin=json.dumps(pod))
    except ProbeError as e:
        return str(e)
    return None


def fetch_cluster(cfg):
    k = ["kubectl", "--context", cfg["kube_context"], "--request-timeout=10s"]
    sel = f"actions.github.com/scale-set-name={cfg['scale_set']}"
    node = cfg["node"]
    scale_set = run_json(k + ["-n", "tuna-ci", "get", "autoscalingrunnersets.actions.github.com",
                              cfg["scale_set"], "-o", "json"])
    return {
        "node": run_json(k + ["get", "node", node, "-o", "json"]),
        "lease": run_json(k + ["-n", "kube-node-lease", "get", "lease", node, "-o", "json"]),
        "stats": run_json(k + ["get", "--raw", f"/api/v1/nodes/{node}/proxy/stats/summary"]),
        "pods": run_json(k + ["get", "pods", "-A", f"--field-selector=spec.nodeName={node}", "-o", "json"])["items"],
        "listeners": run_json(k + ["-n", "arc-systems", "get", "pods", "-l", sel, "-o", "json"])["items"],
        "scale_set": scale_set,
        "refused": admission_refusal(k, scale_set),
        "runners": run_json(k + ["-n", "tuna-ci", "get", "ephemeralrunners.actions.github.com",
                                 "-l", sel, "-o", "json"])["items"],
    }


UNITS = {"": 1, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12,
         "Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40}


def quantity(s):
    m = re.fullmatch(r"([0-9.]+)([A-Za-z]*)", str(s))
    if not m or m[2] not in UNITS:
        raise ProbeError(f"unknown quantity {s!r}")
    return float(m[1]) * UNITS[m[2]]


def requested(containers, resource):
    return sum(quantity(((c.get("resources") or {}).get("requests") or {}).get(resource, 0))
               for c in containers)


def condition(obj, kind):
    return next((c for c in obj["status"].get("conditions") or [] if c["type"] == kind), {})


def cluster_problem(c, cfg, now):
    """Why no job should go to the cluster now, or None."""
    if condition(c["node"], "Ready").get("status") != "True":
        return "node not Ready"
    if c["node"]["spec"].get("unschedulable"):
        return "node cordoned"
    for kind in ("DiskPressure", "MemoryPressure", "PIDPressure"):
        if condition(c["node"], kind).get("status") != "False":
            return kind
    if now - ts(c["lease"]["spec"]["renewTime"]) > NODE_LEASE_MAX_AGE:
        return "node lease stale"
    # The listener runs on karnataka and restarts with k3s; a fresh one may
    # belong to a control plane that is still going up and down.
    ready = [condition(p, "Ready") for p in c["listeners"]]
    if not any(r.get("status") == "True" and
               now - ts(r["lastTransitionTime"]) >= cfg["listener_settle_seconds"] for r in ready):
        return "listener not ready or just restarted"
    stats = c["stats"]["node"]
    if now - ts(stats["cpu"]["time"]) > NODE_LEASE_MAX_AGE:
        return "node stats stale"
    allocatable = c["node"]["status"]["allocatable"]
    if stats["cpu"]["usageNanoCores"] / 1e9 > cfg["max_cpu_fraction"] * quantity(allocatable["cpu"]):
        return "node CPU busy"
    if stats["io"]["psi"]["some"]["avg60"] > cfg["max_io_some_avg60"]:
        return "node IO pressure"
    if c["refused"]:
        return f"runner pods refused: {c['refused']}"
    for r in c["runners"]:
        phase = (r.get("status") or {}).get("phase") or "Pending"
        if phase == "Failed":
            return "runner failed to start"
        if phase == "Pending" and now - ts(r["metadata"]["creationTimestamp"]) > PENDING_MAX_AGE:
            return "runner stuck Pending"
    return None


def cluster_wait(c, jobs, cfg, now):
    """Seconds a new job would wait on the scale set (an estimate)."""
    _, queued = waits(jobs, [cfg["scale_set"]], now, 0)
    live = [r for r in c["runners"]
            if (r.get("status") or {}).get("phase") not in ("Succeeded", "Failed")]
    full = len(live) >= c["scale_set"]["spec"]["maxRunners"]
    if not full:
        template = c["scale_set"]["spec"]["template"]["spec"]["containers"]
        active = [p["spec"]["containers"] for p in c["pods"]
                  if p["status"].get("phase") not in ("Succeeded", "Failed")]
        for res in ("cpu", "memory"):
            used = sum(requested(cs, res) for cs in active)
            if used + requested(template, res) > quantity(c["node"]["status"]["allocatable"][res]):
                full = True
    return max([cfg["full_seconds"] if full else cfg["start_seconds"], *queued])


# --- Decision --------------------------------------------------------------

def decide(state, m, cfg, now):
    """New state from the old one and a measurement.

    m: {"error": str|None, "problem": str|None, "hosted": s|None, "cluster": s|None}
    """
    fresh = 0 <= now - state.get("at", 0) <= cfg["stale_seconds"]
    mode = state.get("mode", HOSTED) if fresh else HOSTED
    streak = state.get("streak", 0) if fresh else 0
    cooldown = state.get("cooldown_until", 0)

    def result(mode, streak, reason, cooldown=cooldown):
        return {"mode": mode, "streak": streak, "reason": reason,
                "cooldown_until": cooldown, "at": now}

    fault = m.get("error") or m.get("problem")
    if fault:
        # Health trips at once, and keeps jobs away while it may still flap.
        return result(HOSTED, 0, fault, now + cfg["cooldown_seconds"])
    hosted, cluster = m["hosted"], m["cluster"]
    if hosted is None:
        # Nothing is waiting anywhere we look, so there is nothing to relieve.
        hosted, note = 0, "too few repositories with hosted jobs"
    else:
        note = f"hosted {hosted:.0f}s, cluster {cluster:.0f}s"
    if mode == HOSTED:
        if now < cooldown:
            return result(HOSTED, 0, f"cooling down; {note}")
        want = hosted >= cfg["overflow_at_seconds"] and cluster + cfg["margin_seconds"] <= hosted
        other = CLUSTER
    else:
        want = hosted < cfg["return_below_seconds"] or cluster >= hosted
        other = HOSTED
    if not want:
        return result(mode, 0, note)
    if streak + 1 < cfg["ticks_to_switch"]:
        return result(mode, streak + 1, f"{note}; {other} if it lasts")
    return result(other, 0, note)


def value_for(mode, now):
    if mode != CLUSTER:
        return HOSTED
    return dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y-%m-%dT%H")


def ours(value):
    """Whether the router may replace this value; anything else is a person's."""
    return value is None or value == HOSTED or bool(LEASE.fullmatch(value))


# --- Tick ------------------------------------------------------------------

def measure(cfg, now):
    try:
        begin = time.monotonic()
        cluster, jobs = fetch_cluster(cfg), fetch_jobs(cfg)
        took = time.monotonic() - begin
        if took > 120:
            raise ProbeError(f"measuring took {took:.0f}s")
        # Ages are relative to the end of the fetch, not its start.
        now += took
        return {"error": None, "problem": cluster_problem(cluster, cfg, now),
                "hosted": hosted_wait(jobs, cfg, now),
                "cluster": cluster_wait(cluster, jobs, cfg, now)}
    except ProbeError as e:
        return {"error": str(e)}
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as e:
        return {"error": f"unexpected data: {type(e).__name__}: {e}"}


def read_variable(repo):
    try:
        return run_json(["gh", "api", f"repos/{repo}/actions/variables/{VARIABLE}"])["value"]
    except ProbeError as e:
        if "HTTP 404" in str(e):
            return None
        raise


def write_variable(repo, value):
    run(["gh", "variable", "set", VARIABLE, "--repo", repo, "--body", value])


def route(repos, mode, apply, clock=time.time):
    """Bring each repository's variable to mode; returns (actions, failed)."""
    actions, failed = {}, False
    for repo in repos:
        try:
            have, want = read_variable(repo), value_for(mode, clock())
            if not ours(have):
                actions[repo] = f"left alone ({have})"
            elif have == want or (have is None and want == HOSTED):
                actions[repo] = f"unchanged ({have or 'unset'})"
            else:
                if apply:
                    write_variable(repo, want)
                actions[repo] = f"{'' if apply else 'would set '}{have or 'unset'} -> {want}"
        except ProbeError as e:
            actions[repo], failed = f"failed: {e}", True
    return actions, failed


def load_state(path):
    try:
        state = json.loads(path.read_text())
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(path)


def main(argv=None):
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", type=pathlib.Path, default=ROOT / "data" / "overflow-router.json")
    ap.add_argument("--state", type=pathlib.Path)
    ap.add_argument("--apply", action="store_true", help="write the variables (default: dry run)")
    a = ap.parse_args(argv)
    cfg = json.loads(a.config.read_text())
    # A dry run keeps its own state: it must not move the live router.
    path = a.state or pathlib.Path(base) / "overflow-router" / ("live.json" if a.apply else "dry-run.json")
    now = time.time()
    m = measure(cfg, now)
    state = decide(load_state(path), m, cfg, now)
    actions, failed = route(cfg["repos"], state["mode"], a.apply)
    save_state(path, state)
    print(json.dumps({"at": dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat(timespec="seconds"),
                      "dry_run": not a.apply, "mode": state["mode"], "reason": state["reason"],
                      "measured": m, "variables": actions}))
    return 2 if failed else 1 if m.get("error") else 0


if __name__ == "__main__":
    sys.exit(main())
