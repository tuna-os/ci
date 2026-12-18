#!/usr/bin/env python3
"""Before/after measurement for merged CI changes (measure-before/after rule).

For each change in CHANGES, collect completed runs of the workflow it
touched in a window before its merge and from its merge until now, and
compare per run: jobs that took a runner, runner-minutes (job
completed - started, summed), billed minutes (each job rounded up to a
whole minute, as GitHub bills hosted Linux), wall time (first job start
to last job end) and job queue wait (started - created).

tuna-desktop artifact retention is measured from the artifacts API:
bytes created per day on PR/merge-queue branches vs main, and the
retention each new artifact was given (expires_at - created_at).

Usage:
  scripts/measure-wins.py --before-days 7 \
      --out data/summaries/ci-wins-2026-12-18.json

Raw runs/jobs are cached under data/raw/ (gitignored) so a re-run
does not refetch. Requires `gh` authenticated (read-only REST).
"""
import argparse, json, math, os, statistics, subprocess, sys, time
from datetime import datetime, timedelta, timezone

ORG = "tuna-os"
# repo, workflow file, PR, merged_at (UTC), what to look at
CHANGES = [
    {"pr": "bst-ci#180", "repo": "bst-ci", "workflow": "test.yml",
     "merged": "2026-12-18T10:26:36Z",
     "what": "four lint/test jobs folded into one"},
    {"pr": "installer#480", "repo": "installer", "workflow": "actions-security.yml",
     "merged": "2026-12-18T10:49:56Z",
     "what": "PR runs skipped unless .github/ or action.yml changes"},
    {"pr": "installer#484", "repo": "installer", "workflow": "promote.yml",
     "merged": "2026-12-18T10:51:20Z",
     "what": "Triage firings collapsed into one concurrency group"},
    {"pr": "tunaos-packages#1317", "repo": "tunaos-packages", "workflow": "lint.yml",
     "merged": "2026-12-18T10:54:04Z",
     "what": "Lint job folded into Python Tests"},
    {"pr": "tuna-desktop#2052", "repo": "tuna-desktop", "workflow": "ci.yml",
     "merged": "2026-12-18T13:58:18Z",
     "what": "gtk-shell and journey run as 5 shards each",
     "lanes": ["gtk-shell", "journey"],
     # the last ci.yml change before #2052 (#2044) merged here; earlier
     # runs ran another lane layout (merge queue slimmed Dec 17 03:00,
     # proof lanes moved beside check Dec 18 00:24), so they don't compare
     "before_from": "2026-12-18T04:31:49Z"},
]
# PENDING (issue #28, docs/main-cancel-superseded.md): once a per-repo
# PR merges, add its entry to CHANGES with the real PR number and
# merged_at from the forge, then re-run after >= 7 days. Do not guess
# dates. Template:
#   {"pr": "<repo>#<n>", "repo": "<repo>", "workflow": "<file>.yml",
#    "merged": "<merged_at UTC>",
#    "what": "superseded main runs cancelled"},
RETENTION = {"pr": "tuna-desktop#2063", "repo": "tuna-desktop",
             "merged": "2026-12-18T15:59:53Z",
             "what": "PR and merge-queue artifacts kept 7 days"}

RAW = os.path.join(os.path.dirname(__file__), "..", "data", "raw")


def gh(path, tries=3):
    for i in range(tries):
        r = subprocess.run(["gh", "api", path], capture_output=True, text=True)
        if not r.returncode:
            return json.loads(r.stdout)
        print(f"gh api {path}: {r.stderr.strip()}", file=sys.stderr)
        time.sleep(5 * (i + 1))
    raise RuntimeError(f"gh api {path} failed {tries} times")


def cached(name, fn):
    p = os.path.join(RAW, name)
    if os.path.exists(p):
        return json.load(open(p))
    v = fn()
    os.makedirs(RAW, exist_ok=True)
    json.dump(v, open(p, "w"))
    return v


def ts(t):
    return datetime.fromisoformat(t.replace("Z", "+00:00")) if t else None


def iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def runs(repo, wf, since, until):
    out, page = [], 1
    q = f"created={iso(since)}..{iso(until)}"
    while True:
        d = gh(f"repos/{ORG}/{repo}/actions/workflows/{wf}/runs"
               f"?status=completed&{q}&per_page=100&page={page}")
        if not d or not d.get("workflow_runs"):
            break
        out += d["workflow_runs"]
        if len(d["workflow_runs"]) < 100:
            break
        page += 1
    return out


def jobs(repo, run):
    key = f"jobs-{repo}-{run['id']}-{run['run_attempt']}.json"

    def fetch():
        out, page = [], 1
        while True:
            d = gh(f"repos/{ORG}/{repo}/actions/runs/{run['id']}/attempts/"
                   f"{run['run_attempt']}/jobs?per_page=100&page={page}")
            if not d:
                break
            out += d.get("jobs", [])
            if len(d.get("jobs", [])) < 100:
                break
            page += 1
        return out
    return cached(key, fetch)


def run_stats(repo, run, lanes=()):
    js = jobs(repo, run)
    ran = [j for j in js if j.get("started_at") and j.get("completed_at")
           and j.get("conclusion") not in ("skipped",)
           and ts(j["completed_at"]) > ts(j["started_at"])]
    if not ran:
        return None
    mins = [(ts(j["completed_at"]) - ts(j["started_at"])).total_seconds() / 60
            for j in ran]
    waits = [(ts(j["started_at"]) - ts(j["created_at"])).total_seconds() / 60
             for j in ran if j.get("created_at")]
    start = min(ts(j["started_at"]) for j in ran)
    end = max(ts(j["completed_at"]) for j in ran)
    s = {"id": run["id"], "event": run["event"], "conclusion": run["conclusion"],
         "created": run["created_at"], "jobs_ran": len(ran),
         "runner_min": sum(mins), "billed_min": sum(math.ceil(m) for m in mins),
         "wall_min": (end - start).total_seconds() / 60,
         "wait_min_p50": statistics.median(waits) if waits else None,
         "end_min": (end - ts(run["created_at"])).total_seconds() / 60}
    t0 = ts(run["created_at"])
    for lane in lanes:
        # a lane = its job and its shards; it is done when its last job ends
        lj = [j for j in ran if j["name"] == lane or j["name"].startswith(lane + "-shard")
              or j["name"].startswith(lane + " ")]
        if lj and all(j["conclusion"] == "success" for j in lj):
            s[f"{lane}_done_min"] = max((ts(j["completed_at"]) - t0).total_seconds() / 60
                                        for j in lj)
    return s


def summarize(rows, keys):
    out = {"runs": len(rows)}
    for k in keys:
        v = [r[k] for r in rows if r.get(k) is not None]
        if v:
            out[k] = {"median": round(statistics.median(v), 1),
                      "mean": round(statistics.mean(v), 1),
                      "total": round(sum(v), 1), "n": len(v)}
    return out


def measure_change(c, before_days, now):
    merged = ts(c["merged"])
    start = ts(c["before_from"]) if c.get("before_from") else merged - timedelta(days=before_days)
    windows = {"before": (start, merged),
               "after": (merged, now)}
    keys = ["jobs_ran", "runner_min", "billed_min", "wall_min", "wait_min_p50"]
    keys += [f"{l}_done_min" for l in c.get("lanes", [])]
    res = dict(c)
    for name, (a, b) in windows.items():
        rs = cached(f"runs-{c['repo']}-{c['workflow']}-{iso(a)}-{iso(b)}.json",
                    lambda: runs(c["repo"], c["workflow"], a, b))
        rs = [r for r in rs if ts(r["created_at"]) >= a and ts(r["created_at"]) < b]
        hours = (b - a).total_seconds() / 3600
        rows = [s for s in (run_stats(c["repo"], r, c.get("lanes", ())) for r in rs) if s]
        conc = {}
        for r in rs:
            conc[r["conclusion"]] = conc.get(r["conclusion"], 0) + 1
        w = {"from": iso(a), "to": iso(b), "hours": round(hours, 1),
             "runs_per_day": round(len(rows) / hours * 24, 1),
             "billed_min_per_day": round(sum(r["billed_min"] for r in rows) / hours * 24, 1),
             "jobs_per_day": round(sum(r["jobs_ran"] for r in rows) / hours * 24, 1),
             "conclusions": dict(sorted(conc.items())),
             "all": summarize(rows, keys)}
        # per event, since PR and push runs differ in shape
        for ev in sorted({r["event"] for r in rows}):
            w[ev] = summarize([r for r in rows if r["event"] == ev], keys)
        for l in c.get("lanes", []):
            # runs where this lane ran and passed: same work before and after
            w[f"{l}_passed"] = summarize([r for r in rows if r.get(f"{l}_done_min") is not None],
                                         keys + ["end_min"])
        # successful runs only, for wall time comparisons
        w["success"] = summarize([r for r in rows if r["conclusion"] == "success"], keys)
        res[name] = w
        print(c["pr"], name, w["all"].get("runs"), file=sys.stderr)
    return res


def measure_retention(before_days, now):
    merged = ts(RETENTION["merged"])
    since = merged - timedelta(days=before_days)

    def fetch():
        out, page, total = [], 1, None
        while True:
            d = gh(f"repos/{ORG}/{RETENTION['repo']}/actions/artifacts"
                   f"?per_page=100&page={page}")
            if not d or not d.get("artifacts"):
                break
            out += [{k: a.get(k) for k in ("id", "name", "size_in_bytes",
                     "created_at", "expires_at", "expired")}
                    | {"branch": (a.get("workflow_run") or {}).get("head_branch")}
                    for a in d["artifacts"]]
            total = d.get("total_count")
            if ts(d["artifacts"][-1]["created_at"]) < since or len(d["artifacts"]) < 100:
                break
            page += 1
        return {"total_count": total, "artifacts": out}
    data = cached(f"artifacts-tuna-desktop-{iso(now)[:13]}.json", fetch)
    arts = [a for a in data["artifacts"] if ts(a["created_at"]) >= since]

    def kind(a):
        b = a.get("branch") or ""
        return "main" if b == "main" else ("merge_queue" if b.startswith("gh-readonly-queue/") else "pr")

    def days(a):
        return round((ts(a["expires_at"]) - ts(a["created_at"])).total_seconds() / 86400)

    res = dict(RETENTION)
    for name, (a, b) in {"before": (since, merged), "after": (merged, now)}.items():
        part = [x for x in arts if a <= ts(x["created_at"]) < b]
        span = (b - a).total_seconds() / 86400
        w = {"from": iso(a), "to": iso(b), "days": round(span, 2)}
        for k in ("pr", "merge_queue", "main"):
            ks = [x for x in part if kind(x) == k]
            gb = sum(x["size_in_bytes"] for x in ks) / 1e9
            ret = {}
            for x in ks:
                ret[days(x)] = ret.get(days(x), 0) + 1
            # storage these artifacts hold at steady state: bytes x days kept
            gb_days = sum(x["size_in_bytes"] * days(x) for x in ks) / 1e9
            w[k] = {"artifacts": len(ks), "gb": round(gb, 2),
                    "gb_per_day": round(gb / span, 2) if span else None,
                    "retention_days_count": dict(sorted(ret.items())),
                    "steady_state_gb": round(gb_days / span, 1) if span else None}
        res[name] = w
    res["total_count_now"] = data.get("total_count")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--before-days", type=int, default=7)
    ap.add_argument("--now", default=None, help="end of the after window (UTC)")
    ap.add_argument("--out")
    ap.add_argument("--only", help="comma list of PRs to measure")
    a = ap.parse_args()
    now = ts(a.now) if a.now else datetime.now(timezone.utc).replace(microsecond=0)
    only = set(a.only.split(",")) if a.only else None
    out = {"generated_at": iso(datetime.now(timezone.utc)), "after_until": iso(now),
           "before_days": a.before_days,
           "note": "runner_min = sum of job run time; billed_min rounds each job up to a whole minute; wall_min = first job start to last job end; *_done_min = minutes from run creation until the lane's last job ends (successful lanes only)",
           "changes": []}
    for c in CHANGES:
        if not only or c["pr"] in only:
            out["changes"].append(measure_change(c, a.before_days, now))
    if not only or RETENTION["pr"] in only:
        out["retention"] = measure_retention(a.before_days, now)
    text = json.dumps(out, indent=1)
    if a.out:
        open(a.out, "w").write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
