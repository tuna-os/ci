#!/usr/bin/env python3
"""timeout-minutes coverage audit (issue #30).

Read-only: for each workflow in the top tuna-os repos, reports per
job whether `timeout-minutes` is set, flags jobs missing it and caps
above a ceiling (default 60). Jobs that call a reusable workflow
with `uses:` are exempt (the callee owns the timeout). Never edits
other repos (Hive-first).

Usage: scripts/timeout-audit.py [--repos a,b,c] [--max 60]
       scripts/timeout-audit.py --dir CHECKOUT --check   (offline lint, exit 1)
Requires `gh` authenticated (read-only) + network for raw files.
Stdlib only: jobs are parsed with a small indentation scanner.
"""
import argparse, pathlib, re, subprocess, sys

DEFAULT_REPOS = ("tuna-desktop,installer,tunaOS,tuna-mail,spindle,"
                 "escape-hatch,gtk-office-suite,tunaos-packages")


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def parse_jobs(txt):
    """Return [(job_id, timeout, reusable)] for one workflow text.

    timeout is an int, a str (expression) or None when missing.
    """
    lines = txt.splitlines()
    i = 0
    while i < len(lines) and not re.match(r"jobs:\s*(#.*)?$", lines[i]):
        i += 1
    jobs, cur, job_ind, key_ind = [], None, None, None
    for line in lines[i + 1:]:
        body = line.split(" #")[0].rstrip()
        if not body.strip() or body.lstrip().startswith("#"):
            continue
        ind = _indent(body)
        if ind == 0:
            break  # next top-level key
        if job_ind is None:
            job_ind = ind
        if ind == job_ind:
            m = re.match(r"\s*([\w.-]+|\"[^\"]+\"|'[^']+')\s*:", body)
            if m:
                cur = [m.group(1).strip("\"'"), None, False]
                jobs.append(cur)
                key_ind = None
            continue
        if cur is None:
            continue
        if key_ind is None:
            key_ind = ind
        if ind != key_ind:
            continue
        m = re.match(r"\s*(timeout-minutes|uses)\s*:\s*(.*)$", body)
        if not m:
            continue
        if m.group(1) == "uses":
            cur[2] = True
        else:
            v = m.group(2).strip().strip("\"'")
            cur[1] = int(v) if v.isdigit() else v
    return [tuple(j) for j in jobs]


def audit(txt, ceiling=60):
    """Return dict: total, explicit, exempt, missing[], oversized[]."""
    res = {"total": 0, "explicit": 0, "exempt": 0,
           "missing": [], "oversized": []}
    for job, to, reusable in parse_jobs(txt):
        if reusable:
            res["exempt"] += 1
            continue
        res["total"] += 1
        if to is None:
            res["missing"].append(job)
            continue
        res["explicit"] += 1
        if isinstance(to, int) and to > ceiling:
            res["oversized"].append((job, to))
    return res


def gh_lines(path):
    r = subprocess.run(["gh", "api", path, "--jq", ".[].name"],
                       capture_output=True, text=True)
    return r.stdout.splitlines() if r.returncode == 0 else []


def fetch(repo, name):
    r = subprocess.run(
        ["gh", "api", f"repos/tuna-os/{repo}/contents/.github/workflows/{name}",
         "-H", "Accept: application/vnd.github.raw"],
        capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def report(label, items, ceiling):
    """items: [(name, text)]. Return (printed block, finding count)."""
    tot = exp = found = 0
    out = []
    for n, txt in items:
        if not txt:
            found += 1  # fail closed: an unreadable file is a finding
            out.append(f"  {n}: fetch failed")
            continue
        r = audit(txt, ceiling)
        tot += r["total"]
        exp += r["explicit"]
        if r["missing"]:
            found += len(r["missing"])
            out.append(f"  {n}: missing timeout-minutes: {', '.join(r['missing'])}")
        for job, to in r["oversized"]:
            found += 1
            out.append(f"  {n}: {job} cap {to} > {ceiling}")
    head = f"\n== {label}: {exp}/{tot} jobs with explicit timeout-minutes"
    return "\n".join([head] + out), found


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos", default=DEFAULT_REPOS)
    ap.add_argument("--max", type=int, default=60, help="cap ceiling (min)")
    ap.add_argument("--dir", help="audit a local checkout (or a workflows "
                    "dir) offline instead of fetching via gh")
    ap.add_argument("--check", action="store_true",
                    help="lint mode: exit 1 if any job is missing a cap or oversized")
    a = ap.parse_args(argv)
    found = 0
    if a.dir:
        base = pathlib.Path(a.dir)
        wf = base / ".github" / "workflows"
        wf = wf if wf.is_dir() else base
        items = [(f.name, f.read_text()) for f in sorted(wf.iterdir())
                 if f.suffix in (".yml", ".yaml")]
        block, found = report(str(base), items, a.max)
        print(block)
        if not items:
            found += 1
            print(f"{base}: no .yml/.yaml workflows found")
    else:
        for repo in a.repos.split(","):
            names = [n for n in gh_lines(f"repos/tuna-os/{repo}/contents/.github/workflows")
                     if n.endswith((".yml", ".yaml"))]
            block, n = report(repo, [(x, fetch(repo, x)) for x in names], a.max)
            found += n
            print(block)
            if not names:
                found += 1
                print(f"{repo}: no workflows listed (fetch failed?)")
    return 1 if a.check and found else 0


if __name__ == "__main__":
    sys.exit(main())
