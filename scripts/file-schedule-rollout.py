#!/usr/bin/env python3
"""File the #29 per-repo rollout issues from docs/schedule-rollout.md.

Dry run by default (prints, no network). With --apply, for each target
runs `gh issue list` to skip repos that already have an open issue with
the title, else `gh issue create`. Needs a gh login that can open
issues in tuna-os repos. Standard library only.
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys

DOC = pathlib.Path(__file__).resolve().parent.parent / "docs" / "schedule-rollout.md"
REFS = "Refs tuna-os/ci#29"
PASTE = re.compile(r"paste\s+the\s+common\s+criteria\s+block\s+above\s+into\s+the\s+filed\s+issue\.")


def sections(text):
    """Return {heading: body} for each '## ' section."""
    parts = re.split(r"^## (.+)$", text, flags=re.M)
    return {parts[i].strip(): parts[i + 1].strip("\n") for i in range(1, len(parts), 2)}


def common_block(secs):
    for h, b in secs.items():
        if h.startswith("Common acceptance criteria"):
            return b.strip()
    raise ValueError("no Common acceptance criteria section")


def make_body(bullets, common):
    bullets = PASTE.sub("see the acceptance criteria below.", bullets)
    return (f"{bullets.strip()}\n\n### Acceptance criteria\n\n{common}\n\n{REFS}\n")


def build_issues(text, extra=()):
    secs = sections(text)
    common = common_block(secs)
    issues = []
    r5 = None
    for h, b in secs.items():
        m = re.match(r"\d+\.\s+tuna-os/([\w.-]+)", h)
        if m:
            t = re.search(r"^\*\*Title:\*\*\s*(.+)$", b, flags=re.M)
            if not t:
                raise ValueError(f"no Title in section {h!r}")
            rest = re.sub(r"^\*\*Title:\*\*.*\n?", "", b, flags=re.M)
            issues.append({"repo": m.group(1), "title": t.group(1).strip(),
                           "body": make_body(rest, common)})
        elif re.match(r"\d+\.\s+Remaining repos", h):
            r5 = b
    if extra:
        if r5 is None:
            raise ValueError("no Remaining repos section")
        t = re.search(r"Title:\s*`([^`]+)`", r5)
        if not t:
            raise ValueError("no title in Remaining repos section")
        generic = " ".join(r5.split())
        for repo in extra:
            issues.append({"repo": repo, "title": t.group(1),
                           "body": make_body(generic, common)})
    return issues


def apply(issues):
    """File each issue; return the number of failures."""
    failed = 0
    for i in issues:
        repo = f"tuna-os/{i['repo']}"
        r = subprocess.run(
            ["gh", "issue", "list", "--repo", repo, "--state", "open",
             "--search", f"{i['title']} in:title", "--limit", "100",
             "--json", "title"],
            capture_output=True, text=True)
        if r.returncode != 0:
            print(f"{repo}: list failed: {r.stderr.strip()}", file=sys.stderr)
            failed += 1
            continue
        try:
            titles = [x.get("title") for x in json.loads(r.stdout or "[]")]
        except (ValueError, AttributeError):
            print(f"{repo}: unparseable list output", file=sys.stderr)
            failed += 1
            continue
        if i["title"] in titles:
            print(f"{repo}: open issue exists, skipping")
            continue
        c = subprocess.run(
            ["gh", "issue", "create", "--repo", repo, "--title", i["title"],
             "--body-file", "-"],
            input=i["body"], capture_output=True, text=True)
        if c.returncode != 0:
            print(f"{repo}: create failed: {c.stderr.strip()}", file=sys.stderr)
            failed += 1
        else:
            print(f"{repo}: created {c.stdout.strip()}")
    return failed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="actually file issues")
    ap.add_argument("--repos", default="", help="extra bare repo names, comma separated")
    a = ap.parse_args(argv)
    extra = [r.strip() for r in a.repos.split(",") if r.strip()]
    issues = build_issues(DOC.read_text(), extra)
    if a.apply:
        return 1 if apply(issues) else 0
    else:
        for i in issues:
            print(f"=== tuna-os/{i['repo']}\nTitle: {i['title']}\n\n{i['body']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
