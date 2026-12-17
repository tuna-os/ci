#!/usr/bin/env python3
"""Workflow trigger/concurrency audit (issues #4/#6).

Read-only: lists .github/workflows in the top tuna-os repos and
flags (a) push+pull_request double-run risk (push not restricted
to main/tags), (b) concurrency groups and their scope,
(c) cancel-in-progress expressions. Output is evidence for
Hive-ready issues in the owning repos — this script never edits
other repos (Hive-first).

Usage: scripts/workflow-audit.py [--repos a,b,c]
Requires `gh` authenticated (read-only) + network for raw files.
"""
import argparse, re, subprocess, urllib.request

def gh_lines(path):
    r = subprocess.run(["gh", "api", path, "--jq", ".[].name"],
                       capture_output=True, text=True)
    return r.stdout.splitlines() if r.returncode == 0 else []

def fetch(repo, name):
    r = subprocess.run(
        ["gh", "api", f"repos/tuna-os/{repo}/contents/.github/workflows/{name}",
         "--jq", ".download_url"], capture_output=True, text=True)
    url = r.stdout.strip()
    if not url:
        return ""
    try:
        return urllib.request.urlopen(url, timeout=20).read().decode("utf8", "ignore")
    except Exception:
        return ""

def triggers(txt):
    m = re.search(r"^on:\s*\n((?:^[ \t]+.*\n?)+)", txt, re.M)
    if m:
        return m.group(1)
    m = re.search(r"^on:\s*(.+)$", txt, re.M)
    return m.group(1) if m else ""

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos", default="tuna-desktop,installer,tunaOS,"
                    "tuna-mail,spindle,escape-hatch,gtk-office-suite,"
                    "tunaos-packages")
    a = ap.parse_args()
    for repo in a.repos.split(","):
        names = [n for n in gh_lines(f"repos/tuna-os/{repo}/contents/.github/workflows")
                 if n.endswith((".yml", ".yaml"))]
        print(f"\n== {repo}: {len(names)} workflows")
        for n in names:
            txt = fetch(repo, n)
            if not txt:
                print(f"  {n}: fetch failed")
                continue
            trig = triggers(txt)
            has_push = bool(re.search(r"(?m)^\s{2}push:", trig)) or "push" in trig
            has_pr = "pull_request" in trig
            pb = re.search(r"push:\s*\n(?:.*\n)*?\s+branches:\s*\[?([^\n\]]+)", trig)
            conc = re.findall(r"concurrency:\s*\n\s+group:\s*(.+)", txt)
            conc += re.findall(r"(?m)^concurrency:\s*(\S.+)$", txt)
            cancel = re.findall(r"cancel-in-progress:\s*(.+)", txt)
            flags = []
            if has_push and has_pr and not pb:
                flags.append("DOUBLE-RUN? push+PR, push branches unrestricted")
            elif has_push and has_pr:
                flags.append(f"push+PR, push branches=[{pb.group(1).strip()}]")
            if conc:
                flags.append(f"concurrency={conc} cancel={cancel or '-'}")
            if flags:
                print(f"  {n}: " + "; ".join(flags))

if __name__ == "__main__":
    main()
