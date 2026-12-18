#!/usr/bin/env python3
"""Surface Konflux build failures as deduped GitHub issues.

Design (James, 2026-12-18): one issue per package+failure-class in
projectbluefin/utah-packages, labels konflux + build-failure, log excerpt,
PipelineRun name, retrigger instruction, auto-close when the package next
succeeds. Only real build failures are filed — infra kills (exit 255,
evictions, DiskPressure), fetch/clone and registry-push failures are
transient/infra and never filed. Volume capped per run; dry-run default.

Input: konflux-mcp snapshot JSON (KONFLUX_STATUS_FILE schema; runs may carry
optional "log_excerpt"). Latest run per component wins: a component whose
latest run succeeded closes its open issue; still-running/pending does
nothing (no flap while a retrigger is in flight).

Dedupe key marker in issue body: <!-- konflux-failure: <pkg>:<class> -->
Existing open issue with marker -> comment only if PipelineRun changed.
"""
import argparse, json, os, re, subprocess, sys

REPO = os.environ.get("KONFLUX_ISSUE_REPO", "projectbluefin/utah-packages")
LABELS = ["konflux", "build-failure"]
FILEABLE = {"build", "lock", "oom"}  # real build failures only
CAP_DEFAULT = 10

def classify(cause):
    c = (cause or "").lower()
    if "oom" in c: return "oom"
    if any(k in c for k in ("diskpressure", "evict", "255", "unknown", "node-pressure", "killed")):
        return "infra"
    if "exit 30" in c or "exit30" in c or "lock" in c: return "lock"
    if "fetch" in c or "clone" in c: return "fetch"
    if "push" in c: return "push"
    if "build" in c or "exit 1" in c or "exit1" in c: return "build"
    return "other"

def latest_per_component(snap):
    latest = {}
    for r in snap["pipelineruns"]:
        k = r["component"]
        if k not in latest or (r.get("started_at") or "") >= (latest[k].get("started_at") or ""):
            latest[k] = r
    return latest

def plan(snap, cap=CAP_DEFAULT):
    """Return (to_file, to_close, skipped) from snapshot, no I/O."""
    to_file, to_close, skipped = [], [], []
    for pkg, r in sorted(latest_per_component(snap).items()):
        if r["reason"] == "Succeeded":
            to_close.append(pkg)
        elif r["reason"] == "Failed":
            cls = classify(r.get("cause"))
            if cls in FILEABLE:
                to_file.append({"package": pkg, "class": cls, "run": r})
            else:
                skipped.append({"package": pkg, "class": cls})
    return to_file[:cap], to_close, skipped + to_file[cap:]

def marker(pkg, cls): return f"<!-- konflux-failure: {pkg}:{cls} -->"

def issue_title(f): return f"Konflux build failure: {f['package']} ({f['class']})"

def issue_body(f):
    r = f["run"]
    excerpt = (r.get("log_excerpt") or r.get("cause") or "(no log excerpt captured)")[-3000:]
    return f"""{marker(f['package'], f['class'])}

Konflux failed to build **{f['package']}** (failure class: `{f['class']}`).
Filed automatically from Konflux status; infra/transient failures are not filed.
Tracking: #1481.

- PipelineRun: `{r['name']}` (namespace `default-tenant`, karnataka)
- Started: {r.get('started_at')}  Finished: {r.get('finished_at')}
- Cause: {r.get('cause') or 'n/a'}

Log excerpt:

```
{excerpt}
```

Retrigger: comment `/test {f['package']}` on the Konflux PR
(currently hanthor/utah-packages#1; prod: the package PR).
This issue auto-closes when {f['package']} next succeeds on Konflux.
"""

def gh(*args, **kw):
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True, **kw).stdout

def find_open(pkg, cls):
    out = gh("issue", "list", "-R", REPO, "--state", "open", "--limit", "100",
             "--search", f'"konflux-failure: {pkg}:{cls}" in:body',
             "--json", "number,body")
    for i in json.loads(out):
        if marker(pkg, cls) in i["body"]:
            return i["number"]
    return None

def ensure_labels():
    existing = {l["name"] for l in json.loads(gh("label", "list", "-R", REPO, "--limit", "200", "--json", "name"))}
    for name, color, desc in [("konflux", "5319e7", "Konflux build infrastructure"),
                              ("build-failure", "d73a4a", "Package build failure on Konflux")]:
        if name not in existing:
            gh("label", "create", name, "-R", REPO, "--color", color, "--description", desc)

def apply(snap, cap=CAP_DEFAULT):
    to_file, to_close, skipped = plan(snap, cap)
    ensure_labels()
    filed, updated, closed = [], [], []
    for f in to_file:
        num = find_open(f["package"], f["class"])
        if num:
            gh("issue", "comment", str(num), "-R", REPO, "--body",
               f"Still failing: PipelineRun `{f['run']['name']}` finished {f['run'].get('finished_at')}.\n\n```\n{(f['run'].get('log_excerpt') or f['run'].get('cause') or '')[-2000:]}\n```")
            updated.append(num)
        else:
            url = gh("issue", "create", "-R", REPO, "--title", issue_title(f),
                     "--body", issue_body(f), "--label", ",".join(LABELS)).strip()
            filed.append(url)
    for pkg in to_close:
        for cls in FILEABLE:
            num = find_open(pkg, cls)
            if num:
                gh("issue", "close", str(num), "-R", REPO, "--comment",
                   f"{pkg} succeeded on Konflux; auto-closing. Reopens as a new issue if it fails again.")
                closed.append(num)
    return {"filed": filed, "updated": updated, "closed": closed, "skipped": skipped}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--snapshot", default=os.environ.get("KONFLUX_STATUS_FILE"))
    ap.add_argument("--cap", type=int, default=CAP_DEFAULT)
    ap.add_argument("--apply", action="store_true", help="actually file/close (default dry-run)")
    a = ap.parse_args()
    if not a.snapshot:
        sys.exit("need --snapshot or KONFLUX_STATUS_FILE")
    snap = json.load(open(a.snapshot))
    if a.apply:
        print(json.dumps(apply(snap, a.cap), indent=2))
    else:
        to_file, to_close, skipped = plan(snap, a.cap)
        print("DRY-RUN would file:")
        for f in to_file:
            print(f"\n=== {issue_title(f)} labels={LABELS}\n{issue_body(f)}")
        print(f"would auto-close issues for succeeded: {to_close}")
        print(f"skipped (infra/transient/over-cap): {skipped}")
