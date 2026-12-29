#!/usr/bin/env python3
"""actions/cache usage audit (issue #23).

Read-only: for each repo, reports total bytes, cache count, bytes per
ref, the biggest keys, and duplicate groups (caches whose key is the
same once run-id, ref and hash suffixes are stripped, or that share a
key across refs) with the bytes deduping would save. Never edits other
repos (Hive-first).

Usage: scripts/cache-audit.py [--repo owner/name ...] [--top 5]
Uses `gh` if authenticated, or public/env-token REST API fallback. Stdlib only.
"""
import argparse, http.client, json, os, re, subprocess, sys, urllib.error, urllib.request
from collections import defaultdict

OWNER = "tuna-os"
DEFAULT_REPOS = ("tuna-desktop,installer,tunaOS,tuna-mail,spindle,"
                 "escape-hatch,gtk-office-suite,tunaos-packages")


def parse_caches(raw):
    """Parse `gh api --paginate` output (concatenated JSON objects, or
    one object) into a flat list of cache dicts."""
    dec, i, out = json.JSONDecoder(), 0, []
    raw = raw.strip()
    while i < len(raw):
        obj, end = dec.raw_decode(raw, i)
        out.extend(obj.get("actions_caches", []))
        i = end
        while i < len(raw) and raw[i].isspace():
            i += 1
    return out


def _is_volatile(tok):
    """Run ids (long digit runs), hashes (hex with a digit, >=8) and
    short numeric run counters are suffix noise."""
    if tok.isdigit():
        return len(tok) >= 5
    return len(tok) >= 8 and re.fullmatch(r"[0-9a-f]+", tok) is not None \
        and any(c.isdigit() for c in tok)


def normalize_key(key, ref=""):
    """Strip run-id, ref and hash components from a cache key."""
    branch = ref.split("/", 2)[-1] if ref.startswith("refs/") else ref
    refpart = re.sub(r"[^A-Za-z0-9]+", "-", branch).strip("-").lower()
    toks = [t for t in re.split(r"[-_]", key.lower()) if t]
    kept = [t for t in toks if not _is_volatile(t)]
    if refpart and refpart not in ("main", "master"):
        joined = "-".join(kept)
        joined = joined.replace(refpart, "")
        kept = [t for t in re.split(r"-+", joined) if t]
    return "-".join(kept)


def summarize(caches, top=5):
    """Totals, per-ref bytes and the biggest keys."""
    by_ref = defaultdict(int)
    for c in caches:
        by_ref[c["ref"]] += c["size_in_bytes"]
    biggest = sorted(caches, key=lambda c: -c["size_in_bytes"])[:top]
    return {
        "total_bytes": sum(c["size_in_bytes"] for c in caches),
        "count": len(caches),
        "by_ref": dict(sorted(by_ref.items(), key=lambda kv: -kv[1])),
        "biggest": [(c["key"], c["ref"], c["size_in_bytes"]) for c in biggest],
    }


def duplicate_groups(caches):
    """Groups of >1 caches sharing a normalized key.

    Saving = group bytes minus the largest member (one copy kept).
    Returned sorted by saving, biggest first.
    """
    groups = defaultdict(list)
    for c in caches:
        groups[normalize_key(c["key"], c["ref"])].append(c)
    res = []
    for norm, members in groups.items():
        if len(members) < 2:
            continue
        sizes = [m["size_in_bytes"] for m in members]
        res.append({
            "key": norm,
            "count": len(members),
            "refs": sorted({m["ref"] for m in members}),
            "bytes": sum(sizes),
            "saving": sum(sizes) - max(sizes),
        })
    return sorted(res, key=lambda g: -g["saving"])


def fmt(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{n}B"
        n /= 1000


def _fetch_rest(repo):
    """Fetch paginated actions caches via the GitHub REST API."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "tuna-os-ci-cache-audit",
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"https://api.github.com/repos/{repo}/actions/caches?per_page=100"
    pages = []
    while url:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as resp:
            pages.append(resp.read().decode("utf-8"))
            link = resp.headers.get("Link", "")
        m = re.search(r'<([^>]+)>;\s*rel="next"', link)
        url = m.group(1) if m else None
    return parse_caches("\n".join(pages))


def fetch(repo):
    """Fetch repo caches via `gh api`, falling back to REST when `gh` fails."""
    cmd = ["gh", "api", "--paginate", "-X", "GET",
           f"/repos/{repo}/actions/caches", "-f", "per_page=100"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
        return parse_caches(out)
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError) as gh_err:
        gh_msg = (gh_err.stderr or "").strip() if hasattr(gh_err, "stderr") else str(gh_err)
        try:
            return _fetch_rest(repo)
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException, ValueError) as rest_err:
            raise subprocess.CalledProcessError(
                1, cmd, stderr=f"{gh_msg or gh_err}; REST fallback: {rest_err}"
            ) from rest_err


def report(repo, caches, top):
    s = summarize(caches, top)
    print(f"## {repo}: {fmt(s['total_bytes'])} in {s['count']} caches")
    for ref, b in list(s["by_ref"].items())[:top]:
        print(f"  ref {ref}: {fmt(b)}")
    for key, ref, b in s["biggest"]:
        print(f"  big {fmt(b)}  {key}  ({ref})")
    dups = duplicate_groups(caches)
    saving = sum(g["saving"] for g in dups)
    print(f"  duplicate groups: {len(dups)}, dedupe would save {fmt(saving)}")
    for g in dups[:top]:
        print(f"    save {fmt(g['saving'])} of {fmt(g['bytes'])}: "
              f"{g['key']} x{g['count']} across {len(g['refs'])} ref(s)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", action="append", metavar="OWNER/NAME",
                    help="owner/name; repeatable (default: top tuna-os repos)")
    ap.add_argument("--top", type=int, default=5)
    a = ap.parse_args(argv)
    repos = a.repo or [f"{OWNER}/{r}" for r in DEFAULT_REPOS.split(",")]
    rc = 0
    for repo in repos:
        try:
            report(repo, fetch(repo), a.top)
        except subprocess.CalledProcessError as e:
            msg = (e.stderr if e.stderr is not None else str(e)).strip()
            print(f"## {repo}: gh failed: {msg}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
