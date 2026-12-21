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

Main-cancel mode (issue #28), one row per workflow:
  scripts/workflow-audit.py --repos spindle,tuna-mail,hive,gtk --main-cancel
  scripts/workflow-audit.py --dir CHECKOUT --main-cancel   (offline, no gh)
publishes_hint is a keyword heuristic and needs human confirmation.
"""
import argparse, pathlib, re, subprocess, urllib.request

def gh_lines(path):
    r = subprocess.run(["gh", "api", path, "--jq", ".[].name"],
                       capture_output=True, text=True)
    return r.stdout.splitlines() if r.returncode == 0 else None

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
    lines = txt.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(?:on|'on'|\"on\"):\s*(.*)$", line)
        if m:
            rest = re.sub(r"(?:^|\s)#.*$", "", m.group(1)).strip()
            return rest if rest else "\n".join(_block(lines, i))
    return ""

PUBLISH_RE = re.compile(
    r"docker\s+push|push:\s*true|gh\s+release|softprops/action-gh-release"
    r"|upload-artifact|publish|deploy|cosign\s+sign", re.I)
_RANK = {"yes": 3, "expr": 2, "pr-only": 1, "no": 0}


def _strip_comments(txt):
    return "\n".join(l for l in txt.splitlines() if not l.lstrip().startswith("#"))


def _unq(v):
    v = re.sub(r"\s+#.*$", "", v.strip()).strip()
    return v.strip("'\"")


def _block(lines, i):
    """Lines after lines[i] that are indented deeper than it."""
    ind = len(lines[i]) - len(lines[i].lstrip())
    out = []
    for l in lines[i + 1:]:
        if l.strip() and len(l) - len(l.lstrip()) <= ind:
            break
        out.append(l)
    return out


def cancel_class(val):
    v = _unq(val)
    inner = re.sub(r"^\$\{\{\s*|\s*\}\}$", "", v)
    if inner.lower() == "true":
        return "yes"
    if inner.lower() == "false":
        return "no"
    if "pull_request" in v or "event_name" in v:
        return "pr-only"
    return "expr"


def _literal_count(value):
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        return len(_split_yaml_items(value))
    if not value:
        return None
    if "${{" in value:
        return None
    return 1


def _matrix_details(text):
    """Return each job matrix's base Cartesian size and strategy settings."""
    lines = _strip_comments(text).splitlines()
    matrices = []
    for i, line in enumerate(lines):
        sm = re.match(r"^(\s*)strategy:\s*$", line)
        if not sm:
            continue
        strategy = _block(lines, i)
        matrix_index = next((n for n, item in enumerate(strategy)
                             if re.match(r"^\s*matrix:\s*$", item)), None)
        if matrix_index is None:
            continue
        matrix_match = re.match(r"^(\s*)matrix:\s*$", strategy[matrix_index])
        matrix_indent = len(matrix_match.group(1))
        matrix_lines = _block(strategy, matrix_index)
        dimensions = {}
        include_count, exclude_count = 0, 0

        def block_item_count(index):
            count = 0
            for child in matrix_lines[index + 1:]:
                if child.strip() and len(child) - len(child.lstrip()) <= matrix_indent + 2:
                    break
                if (len(child) - len(child.lstrip()) == matrix_indent + 4
                        and child.lstrip().startswith("-")):
                    count += 1
            return count

        for n, item in enumerate(matrix_lines):
            key_match = re.match(r"^(\s*)([^:#]+):\s*(.*)$", item)
            if not key_match or len(key_match.group(1)) != matrix_indent + 2:
                continue
            key, value = key_match.group(2).strip(), key_match.group(3).strip()
            if key in ("include", "exclude"):
                count = _literal_count(value)
                if count is None:
                    count = block_item_count(n)
                if key == "include":
                    include_count = count
                else:
                    exclude_count = count
                continue
            count = _literal_count(value)
            if count is None and not value:
                count = block_item_count(n)
            dimensions[key] = count
        size = 1
        for count in dimensions.values():
            if count is None:
                size = None
                break
            size *= count
        if not dimensions:
            size = include_count or None

        def strategy_value(key):
            match = re.search(rf"(?m)^\s+{re.escape(key)}:\s*([^#\n]+)",
                              "\n".join(strategy))
            return _unq(match.group(1)) if match else None

        fail_fast = strategy_value("fail-fast")
        if fail_fast is not None:
            fail_fast = {"true": True, "false": False}.get(fail_fast.lower(), fail_fast)
        job_name = "?"
        for before in reversed(lines[:i]):
            jm = re.match(r"^  ([^ #][^:]*):\s*$", before)
            if jm:
                job_name = jm.group(1)
                break
        matrices.append({"job": job_name, "dimensions": dimensions, "size": size,
                         "size_basis": "cartesian" if dimensions else "include-only",
                         "include_rows": include_count, "exclude_rows": exclude_count,
                         "max_parallel": strategy_value("max-parallel"),
                         "fail_fast": fail_fast})
    return matrices


def _split_yaml_items(raw):
    """Extract normalized scalar items from an inline scalar/list or `- ...` block."""
    items = []
    for line in raw.splitlines():
        s = re.sub(r"(?:^|\s)#.*$", "", line).strip()
        if not s:
            continue
        if s.startswith("[") and s.endswith("]"):
            for part in _split_flow_items(s[1:-1]):
                v = _unq(part)
                if v:
                    items.append(v)
        elif s.startswith("-"):
            v = _unq(s[1:])
            if v:
                items.append(v)
        else:
            v = _unq(s)
            if v:
                items.append(v)
    return items


def _split_flow_items(raw):
    """Split flow-style YAML items without splitting nested or quoted commas."""
    items, start = [], 0
    square, curly, quote = 0, 0, None
    i = 0
    while i < len(raw):
        char = raw[i]
        if quote:
            if char == "\\" and quote == '"':
                i += 2
                continue
            if char == quote:
                if quote == "'" and i + 1 < len(raw) and raw[i + 1] == "'":
                    i += 2
                    continue
                quote = None
        elif char in ("'", '"'):
            quote = char
        elif char == "[":
            square += 1
        elif char == "]":
            square -= 1
        elif char == "{":
            curly += 1
        elif char == "}":
            curly -= 1
        elif char == "," and square == 0 and curly == 0:
            items.append(raw[start:i].strip())
            start = i + 1
        i += 1
    items.append(raw[start:].strip())
    return items


def _push_unrestricted(trig):
    """(has_push, unrestricted) from the `on:` body text."""
    lines = trig.splitlines()
    for i, l in enumerate(lines):
        m = re.match(r"\s+push:[ \t]*(.*)$", l)
        if m:
            rest = re.sub(r"(?:^|\s)#.*$", "", m.group(1)).strip()
            is_flow = rest.startswith("{")
            body = rest if is_flow else "\n".join(_block(lines, i))
            pat = (r"\b{}:[ \t]*(\[[^\]]*\]|[^,}}\n]+)" if is_flow
                   else r"(?m)^\s*{}:[ \t]*(.*(?:\n[ \t]+-.*)*)")
            for k in ("branches", "tags"):
                mm = re.search(pat.format(k), body)
                if mm:
                    items = _split_yaml_items(mm.group(1))
                    if not items or any(x not in ("**", "*") for x in items):
                        return True, False
            return True, True
    # flow form: on: [push, pull_request] / on: push
    if re.search(r"\bpush\b", trig) and not re.search(r"\w:", trig):
        return True, True
    return False, False


def classify_main_cancel(text):
    """Pure: classify one workflow's YAML text (no YAML dependency)."""
    text = _strip_comments(text)
    lines = text.splitlines()
    groups, cancels = [], []
    for i, l in enumerate(lines):
        m = re.match(r"\s*concurrency:\s*(.*)$", l)
        if not m:
            continue
        rest = re.sub(r"(?:^|\s)#.*$", "", m.group(1)).strip()
        is_flow = rest.startswith("{")
        if is_flow:
            body = rest
        elif rest:
            groups.append(_unq(rest))
            continue
        else:
            body = "\n".join(_block(lines, i))
        val = r"(?:\$\{\{.*?\}\}|\"[^\"]*\"|'[^']*'|[^\n,}])+" if is_flow else r"[^\n]+"
        pre = r"\b" if is_flow else r"(?m)^\s*"
        g = re.search(rf"{pre}group:[ \t]*({val})", body)
        c = re.search(rf"{pre}cancel-in-progress:[ \t]*({val})", body)
        if g:
            groups.append(_unq(g.group(1)))
        if c:
            cancels.append(_unq(c.group(1)))
    classes = [cancel_class(c) for c in cancels]
    main_cancel = max(classes, key=_RANK.get) if classes else "no"
    trig = triggers(text)
    has_push, unrestricted = _push_unrestricted(trig)
    has_pr = "pull_request" in trig
    path_filterable = bool(re.search(r"(?m)^\s+(?:paths|paths-ignore):", trig))
    return {
        "groups": groups,
        "cancel": cancels,
        "main_cancel": main_cancel,
        "group_has_event_name": any("event_name" in g for g in groups),
        "double_run": has_push and has_pr and unrestricted,
        "max_parallel": [_unq(m) for m in
                         re.findall(r"(?m)^\s*max-parallel:[ \t]*(.+)$", text)],
        "merge_group": bool(re.search(r"\bmerge_group\b", trig)),
        "publishes_hint": bool(PUBLISH_RE.search(text)),
        "matrices": _matrix_details(text),
        "path_filterable": path_filterable,
    }


def main_cancel_row(name, text):
    r = classify_main_cancel(text)
    matrices = [
        (f"{{job={m['job']},size={m['size']}({m['size_basis']}),"
         f"max_parallel={m['max_parallel']},fail_fast={m['fail_fast']},"
         f"include_rows={m['include_rows']},exclude_rows={m['exclude_rows']},"
         f"dimensions={m['dimensions']}}}")
        for m in r["matrices"]
    ]
    return (f"  {name}: main_cancel={r['main_cancel']} "
            f"group_has_event_name={r['group_has_event_name']} "
            f"double_run={r['double_run']} "
            f"max_parallel={r['max_parallel']} merge_group={r['merge_group']} "
            f"path_filterable={r['path_filterable']} matrices={matrices or '-'} "
            f"publishes_hint={r['publishes_hint']} (hint, confirm by hand) "
            f"groups={r['groups'] or '-'} cancel={r['cancel'] or '-'}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos", default="tuna-desktop,installer,tunaOS,"
                    "tuna-mail,spindle,escape-hatch,gtk-office-suite,"
                    "tunaos-packages")
    ap.add_argument("--dir", help="audit a local checkout (or workflows dir) "
                    "offline; implies --main-cancel")
    ap.add_argument("--main-cancel", action="store_true",
                    help="print one main-cancel classification row per workflow")
    a = ap.parse_args(argv)
    if a.dir:
        base = pathlib.Path(a.dir)
        wf = base / ".github" / "workflows"
        wf = wf if wf.is_dir() else base
        files = [f for f in sorted(wf.iterdir()) if f.suffix in (".yml", ".yaml")]
        print(f"\n== {base}: {len(files)} workflows")
        for f in files:
            print(main_cancel_row(f.name, f.read_text()))
        return
    for repo in a.repos.split(","):
        listing = gh_lines(f"repos/tuna-os/{repo}/contents/.github/workflows")
        if listing is None:
            print(f"\n== {repo}: ERROR could not list workflows (gh failed)")
            continue
        names = [n for n in listing if n.endswith((".yml", ".yaml"))]
        print(f"\n== {repo}: {len(names)} workflows")
        for n in names:
            txt = fetch(repo, n)
            if not txt:
                print(f"  {n}: ERROR fetch failed")
                continue
            if a.main_cancel:
                print(main_cancel_row(n, txt))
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
