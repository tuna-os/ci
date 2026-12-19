#!/usr/bin/env python3
"""Wait-polling and upload-artifact audit (issue #32).

Read-only: for each tuna-os repo and workflow reports (a) jobs that poll
the checks/runs API in a loop (or have a step named 'Wait for check') and
could use `needs:` instead, (b) every actions/upload-artifact use with or
without `compression-level`, (c) upload paths that look already
compressed (.zst .xz .gz .tar.* .zip .oci .raw .img). Prints an org
summary. Never edits other repos (Hive-first).

Usage: scripts/wait-audit.py [--repos a,b,c]
Requires `gh` authenticated (read-only) + network for raw files.
Stdlib only; parsing lives in pure functions (see tests/test_wait_audit.py).
"""
import argparse, re, subprocess, urllib.request

DEFAULT_REPOS = ("tuna-desktop,installer,tunaOS,tuna-mail,spindle,"
                 "escape-hatch,gtk-office-suite,tunaos-packages,bst-ci,ci")

COMPRESSED_RE = re.compile(
    r"\.(?:zst|xz|gz|tgz|bz2|zip|oci|raw|img)\b|\.tar(?:\.|\b)", re.I)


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


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def split_jobs(txt):
    """{job_id: block_text} for the top-level `jobs:` mapping."""
    lines = txt.splitlines()
    start = next((i for i, l in enumerate(lines) if re.match(r"jobs:\s*(#.*)?$", l)), None)
    if start is None:
        return {}
    jobs, cur, key_indent = {}, None, None
    for l in lines[start + 1:]:
        if not l.strip() or l.lstrip().startswith("#"):
            if cur:
                jobs[cur].append(l)
            continue
        if _indent(l) == 0:
            break
        m = re.match(r"\s+([A-Za-z0-9_-]+):\s*(?:#.*)?$", l)
        if m and (key_indent is None or _indent(l) == key_indent):
            key_indent = _indent(l)
            cur = m.group(1)
            jobs[cur] = []
            continue
        if cur:
            jobs[cur].append(l)
    return {k: "\n".join(v) for k, v in jobs.items()}


def has_needs(block):
    return bool(re.search(r"(?m)^\s+needs:\s*(\S|\n)", block))


def is_wait_polling(block):
    """Job loops/sleeps against the checks or runs API, or has a wait step."""
    named = re.search(r"(?mi)^\s*-?\s*name:\s*['\"]?wait\s+(?:for|on)\b[^\n]*check", block)
    api = re.search(r"check-runs|check-suites|actions/runs|gh\s+run\s+(?:list|view|watch)"
                    r"|gh\s+pr\s+checks|commits/[^\s]*/status", block)
    loop = re.search(r"\b(?:while|until)\b", block) and re.search(r"\bsleep\b", block)
    return bool(named or (api and loop))


def upload_steps(txt):
    """[{path, compression_level}] for each actions/upload-artifact use."""
    lines = txt.splitlines()
    out = []
    for i, l in enumerate(lines):
        m = re.match(r"(\s*)(-\s+)?uses:\s*actions/upload-artifact@", l)
        if not m:
            continue
        base = len(m.group(1)) + (len(m.group(2)) if m.group(2) else 0)
        body = []
        for n in lines[i + 1:]:
            if n.strip() and _indent(n) < base:
                break
            body.append(n)
        block = "\n".join(body)
        cl = re.search(r"(?m)^\s*compression-level:\s*['\"]?(\d+)", block)
        pm = re.search(r"(?m)^(\s*)path:\s*(?:[|>][-+]?\s*)?(.*)$", block)
        path = ""
        if pm:
            path = pm.group(2).strip()
            if not path:
                pi = len(pm.group(1))
                extra = []
                for n in block[pm.end():].splitlines()[1:]:
                    if n.strip() and _indent(n) <= pi:
                        break
                    extra.append(n.strip())
                path = "\n".join(e for e in extra if e)
        out.append({"path": path, "compression_level": int(cl.group(1)) if cl else None,
                    "compressed_path": looks_compressed(path)})
    return out


def looks_compressed(path):
    return bool(COMPRESSED_RE.search(path or ""))


def audit(txt):
    jobs = split_jobs(txt)
    polling = [{"job": j, "has_needs": has_needs(b)} for j, b in jobs.items()
               if is_wait_polling(b)]
    uploads = upload_steps(txt)
    return {"polling": polling, "uploads": uploads}


def summarize(results):
    ups = [u for r in results for u in r["uploads"]]
    return {
        "polling_jobs": sum(len(r["polling"]) for r in results),
        "uploads": len(ups),
        "with_compression_level": sum(u["compression_level"] is not None for u in ups),
        "compressed_paths": sum(u["compressed_path"] for u in ups),
        "compressed_without_level_0": sum(
            u["compressed_path"] and u["compression_level"] != 0 for u in ups),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos", default=DEFAULT_REPOS)
    a = ap.parse_args()
    found = []
    for repo in a.repos.split(","):
        names = [n for n in gh_lines(f"repos/tuna-os/{repo}/contents/.github/workflows")
                 if n.endswith((".yml", ".yaml"))]
        for n in names:
            txt = fetch(repo, n)
            if not txt:
                print(f"{repo}/{n}: fetch failed")
                continue
            r = audit(txt)
            if not r["polling"] and not r["uploads"]:
                continue
            found.append(r)
            print(f"\n{repo}/{n}")
            for p in r["polling"]:
                print(f"  POLLING job '{p['job']}' (has needs={p['has_needs']})")
            for u in r["uploads"]:
                cl = u["compression_level"]
                print(f"  upload path={u['path'].splitlines()[0] if u['path'] else '?'!r} "
                      f"compression-level={'unset' if cl is None else cl}"
                      + ("  ALREADY-COMPRESSED" if u["compressed_path"] else ""))
    s = summarize(found)
    print("\n== org summary")
    print(f"wait-polling jobs: {s['polling_jobs']}")
    print(f"upload-artifact uses: {s['uploads']}; with compression-level: "
          f"{s['with_compression_level']}")
    print(f"already-compressed paths: {s['compressed_paths']}; "
          f"without compression-level 0: {s['compressed_without_level_0']}")


if __name__ == "__main__":
    main()
