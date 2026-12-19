#!/usr/bin/env python3
"""File the #28 per-repo issues from docs/main-cancel-superseded.md.

Dry run by default (prints, no network). With --apply, for each target
runs `gh issue list` to skip repos that already have an open issue with
the exact title, else `gh issue create`. Needs a gh login that can open
issues in tuna-os repos. Standard library only.
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys

DOC = pathlib.Path(__file__).resolve().parent.parent / "docs" / "main-cancel-superseded.md"
REFS = "Refs tuna-os/ci#28"
COMMON_REF = re.compile(r"\bcommon\s+criteria\s+above\b")


def sections(text):
    """Return {heading: body} for each '## ' section."""
    parts = re.split(r"^## (.+)$", text, flags=re.M)
    return {parts[i].strip(): parts[i + 1].strip("\n") for i in range(1, len(parts), 2)}


def common_block(secs):
    """Extract the Common acceptance criteria section."""
    for heading, body in secs.items():
        if heading.startswith("Common acceptance criteria"):
            return body.strip()
    raise ValueError("no Common acceptance criteria section")


def make_body(bullets, common):
    """Inline common acceptance criteria and trailing issue reference."""
    bullets = COMMON_REF.sub("see the acceptance criteria below", bullets)
    return f"{bullets.strip()}\n\n### Acceptance criteria\n\n{common}\n\n{REFS}\n"


def build_issues(text, repos=()):
    """Parse per-repo issue specs from markdown text."""
    secs = sections(text)
    common = common_block(secs)
    issues = []
    for heading, body in secs.items():
        m = re.match(r"\d+\.\s+tuna-os/([\w.-]+)", heading)
        if not m:
            continue
        title_match = re.search(r"^\*\*Title:\*\*\s*(.+)$", body, flags=re.M)
        if not title_match:
            raise ValueError(f"no Title in section {heading!r}")
        rest = re.sub(r"^\*\*Title:\*\*.*\n?", "", body, flags=re.M)
        issues.append({
            "repo": m.group(1),
            "title": title_match.group(1).strip(),
            "body": make_body(rest, common),
        })
    if repos:
        wanted = set(repos)
        known = {i["repo"] for i in issues}
        unknown = sorted(wanted - known)
        if unknown:
            raise ValueError(f"unknown repo(s): {', '.join(unknown)}")
        issues = [i for i in issues if i["repo"] in wanted]
    return issues


def _has_open_issue(repo, title):
    """Return (exists, error_message) for exact-title open issue check."""
    res = subprocess.run(
        ["gh", "issue", "list", "--repo", repo, "--state", "open",
         "--search", f"{title} in:title", "--limit", "100", "--json", "title"],
        capture_output=True, text=True)
    if res.returncode != 0:
        return None, f"{repo}: list failed: {res.stderr.strip()}"
    try:
        items = json.loads(res.stdout or "[]")
        titles = [item.get("title") for item in items]
    except (ValueError, AttributeError):
        return None, f"{repo}: unparseable list output"
    return title in titles, None


def apply(issues):
    """File each missing issue; return the number of failures."""
    failed = 0
    for issue in issues:
        repo = f"tuna-os/{issue['repo']}"
        exists, err = _has_open_issue(repo, issue["title"])
        if err:
            print(err, file=sys.stderr)
            failed += 1
            continue
        if exists:
            print(f"{repo}: open issue exists, skipping")
            continue
        created = subprocess.run(
            ["gh", "issue", "create", "--repo", repo, "--title", issue["title"],
             "--body-file", "-"],
            input=issue["body"], capture_output=True, text=True)
        if created.returncode != 0:
            print(f"{repo}: create failed: {created.stderr.strip()}", file=sys.stderr)
            failed += 1
        else:
            print(f"{repo}: created {created.stdout.strip()}")
    return failed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="actually file issues")
    ap.add_argument("--repos", default="",
                    help="comma-separated subset of target bare repo names")
    args = ap.parse_args(argv)
    repos = [r.strip() for r in args.repos.split(",") if r.strip()]
    issues = build_issues(DOC.read_text(), repos)
    if args.apply:
        return 1 if apply(issues) else 0
    for issue in issues:
        print(f"=== tuna-os/{issue['repo']}\nTitle: {issue['title']}\n\n{issue['body']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
