#!/usr/bin/env python3
"""PaC check-run measurement (issue #67, admission-cap follow-up).

Read-only: for tuna-os repos, lists default-branch commits and recent PR
head commits in a UTC window, reads their check runs, and reports only
Pipelines-as-Code (PaC) results. It needs no cluster access: GitHub check
runs are the source, so the numbers cover only PaC runs that report to
GitHub; hand-made PipelineRuns are excluded. The in-progress figure is a
proxy from check-run start/end overlap, not the cluster's running count.

Usage:
  scripts/pac-checks-measure.py --since 2026-12-18 --until 2026-12-20 \
      --split 2026-12-21T00:00:00Z --out pac.json --markdown pac.md

Requires `gh` authenticated (read-only). Stdlib only; parsing lives in
pure functions (see tests/test_pac_checks_measure.py).

Exit codes: 0 complete; 2 partial results (a repo or commit could not be
read, including when no repo could be read, or the API/time/SHA cap was
hit; JSON and Markdown are still written); 64 bad arguments (nothing
written).

Budget: --max-api-calls is shared out evenly. Before each repo, its share
is (calls left) / (repos left), so unused calls roll over and no repo is
skipped because an earlier one was large. A repo stops at its share and is
reported as incomplete (`share_exhausted`). PR enumeration stops at half
of the share so the rest goes to reading check runs (PR listing stops at
a quarter); PRs left unscanned are counted in `prs_skipped`. Only the global call, time or rate-limit
cap stops the run and lists later repos as not attempted.

Limits: PR runs are a lower bound. A PR commit is read only when its
committer date is in the window (or its current head was updated in it),
so runs on commits pushed earlier and re-run later are not seen.
"""
import argparse
import json
import re
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

DEFAULT_REPOS = ("cluster,gtk-office-suite,hive-lite,installer,spindle,"
                 "tuna-desktop,tunaOS,tunaos-packages")
PAC_PREFIX = "Pipelines as Code CI /"
PAC_APP_NAMES = {"pipelines as code"}
PAC_APP_SLUGS = {"pipelines-as-code"}
# PaC/Tekton's own timeout wording, case-insensitive, one line at a time.
# The bare word "timeout" is not enough: PaC summaries embed failed-task log
# excerpts, and "npm ERR! network connection timeout" is a build failure.
TIMEOUT_RE = re.compile(
    r"PipelineRunTimeout"
    r"|PipelineRun\b[^\n]*\btimed out"
    r"|PipelineRun\b[^\n]*\bexceeded\b[^\n]*\btimeout"
    r"|PipelineRun\b[^\n]*\bfailed to finish within",
    re.I)
PER_PAGE = 100
EXIT_PARTIAL = 2
EXIT_USAGE = 64


class ReadError(Exception):
    """A repo or API endpoint could not be read."""


class Parser(argparse.ArgumentParser):
    """argparse exits 2 on bad usage; 2 is reserved here for partial results."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


class BudgetExhausted(Exception):
    """The API call or wall-clock cap was reached.

    `partial` holds the items a paged listing had read before the cap hit
    (None when the error did not come from a listing).
    """

    partial = None


class RepoShareExhausted(BudgetExhausted):
    """One repo used its share of the API budget; later repos still run."""


NAME_RE = re.compile(r"[A-Za-z0-9._-]+")


def valid_name(name):
    """An org or repo name that cannot alter the API path."""
    return bool(NAME_RE.fullmatch(name)) and set(name) != {"."}


def parse_time(value):
    """ISO-8601 timestamp/date to an aware UTC datetime, or None."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def utc_day_start(day):
    return datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)


def make_windows(since, until, split=None):
    """[(label, start, end)] for inclusive UTC dates, split optionally.

    `since`/`until` are YYYY-MM-DD; `until` covers the whole day. A split
    timestamp must fall inside the window and gives before/after halves.
    """
    start = utc_day_start(datetime.strptime(since, "%Y-%m-%d").date())
    last = datetime.strptime(until, "%Y-%m-%d").date()
    if last < start.date():
        raise ValueError("--since must be on or before --until")
    end = utc_day_start(last + timedelta(days=1))
    if not split:
        return [("all", start, end)]
    cut = parse_time(split)
    if cut is None:
        raise ValueError("--split must be an ISO-8601 timestamp")
    if not start < cut < end:
        raise ValueError("--split must fall inside the --since/--until window")
    return [("before", start, cut), ("after", cut, end)]


def is_pac_check(check):
    """Keep a check named 'Pipelines as Code CI / ...' or owned by the PaC app."""
    if str(check.get("name") or "").startswith(PAC_PREFIX):
        return True
    app = check.get("app") or {}
    name = str(app.get("name") or "").casefold()
    slug = str(app.get("slug") or "").casefold()
    return name in PAC_APP_NAMES or slug in PAC_APP_SLUGS


def is_timeout(check):
    """timed_out, or a failed check whose output states a PipelineRun timeout.

    The text is only consulted for `failure` conclusions, and only PaC's own
    PipelineRun timeout wording counts (TIMEOUT_RE). A successful or
    cancelled check that mentions a timeout, and a failed build whose log
    says "connection timeout", are not timed-out runs.
    """
    conclusion = str(check.get("conclusion") or "").casefold()
    if conclusion == "timed_out":
        return True
    if conclusion != "failure":
        return False
    output = check.get("output") or {}
    text = "\n".join(str(output.get(k) or "") for k in ("title", "summary"))
    return bool(TIMEOUT_RE.search(text))


def duration_seconds(check):
    """started_at -> completed_at in seconds, or None when not measurable."""
    start, end = parse_time(check.get("started_at")), parse_time(check.get("completed_at"))
    if start is None or end is None or end < start:
        return None
    return (end - start).total_seconds()


def percentile(values, p):
    """Linear-interpolation percentile (p in [0, 100]); None when empty."""
    vals = sorted(values)
    if not vals:
        return None
    if len(vals) == 1:
        return float(vals[0])
    rank = (len(vals) - 1) * p / 100.0
    low = int(rank)
    high = min(low + 1, len(vals) - 1)
    return vals[low] + (vals[high] - vals[low]) * (rank - low)


def check_interval(check):
    """(start, end) datetimes for a check run, or None."""
    start = parse_time(check.get("started_at"))
    end = parse_time(check.get("completed_at"))
    if start is None:
        return None
    if end is None:
        return start, None
    return (start, end) if end >= start else None


def concurrency_sweep(intervals, start=None, end=None):
    """Peak and time-weighted mean overlap of [start, end) intervals.

    With a window (`start`/`end`), intervals are clipped to it and the mean
    is over the whole window. Without one, the mean is over the span from
    the first start to the last end. Touching intervals do not overlap.
    """
    clipped = []
    for raw_start, raw_end in intervals:
        s, e = parse_time(raw_start), parse_time(raw_end)
        if s is None or e is None or e <= s:
            continue
        if start is not None and end is not None:
            s, e = max(s, start), min(e, end)
            if e <= s:
                continue
        clipped.append((s, e))
    if not clipped:
        return {"peak": 0, "mean": 0.0}
    span_start = start if start is not None else min(s for s, _ in clipped)
    span_end = end if end is not None else max(e for _, e in clipped)
    events = []
    for s, e in clipped:
        events.append((s, 1))
        events.append((e, -1))
    events.sort(key=lambda item: (item[0], item[1]))
    peak = level = 0
    area = 0.0
    previous = span_start
    for moment, delta in events:
        if moment > span_end:
            break
        area += level * (moment - previous).total_seconds()
        level += delta
        peak = max(peak, level)
        previous = moment
    area += level * (span_end - previous).total_seconds()
    span = (span_end - span_start).total_seconds()
    return {"peak": peak, "mean": round(area / span, 3) if span > 0 else 0.0}


def summarize_checks(checks, start, end):
    """One measurement window from PaC check runs.

    Finished counts use completed_at in [start, end). Duration is
    started_at -> completed_at. The concurrency proxy sweeps every check
    interval and clips it to the window. A check with no completed_at counts
    only in the window that contains its started_at, running to that
    window's end; later windows ignore it. `unfinished_in_progress` is the
    number of such checks in this window.
    """
    finished = []
    for check in checks:
        completed = parse_time(check.get("completed_at"))
        if completed is not None and start <= completed < end:
            finished.append(check)
    n = len(finished)
    succeeded = sum(1 for c in finished if c.get("conclusion") == "success")
    timeouts = sum(1 for c in finished if is_timeout(c))
    cancelled = sum(1 for c in finished if c.get("conclusion") == "cancelled")
    durations = [d for d in (duration_seconds(c) for c in finished) if d is not None]
    intervals = []
    unfinished = 0
    for check in checks:
        interval = check_interval(check)
        if interval is None:
            continue
        s, e = interval
        if e is None:
            if not start <= s < end:
                continue
            unfinished += 1
            e = end
        intervals.append((s, e))
    overlap = concurrency_sweep(intervals, start, end)
    median = percentile(durations, 50)
    p90 = percentile(durations, 90)
    return {
        "finished": n,
        "succeeded": succeeded,
        "succeeded_share": round(succeeded / n, 4) if n else None,
        "timeouts": timeouts,
        "timeout_share": round(timeouts / n, 4) if n else None,
        "cancelled": cancelled,
        "duration_samples": len(durations),
        "median_duration_seconds": round(median, 1) if median is not None else None,
        "p90_duration_seconds": round(p90, 1) if p90 is not None else None,
        "median_duration_min": round(median / 60, 2) if median is not None else None,
        "p90_duration_min": round(p90 / 60, 2) if p90 is not None else None,
        "peak_in_progress": overlap["peak"],
        "mean_in_progress": overlap["mean"],
        "unfinished_in_progress": unfinished,
    }


def pr_head_shas(pulls, start, end):
    """Head SHAs of PRs updated in [start, end), deduped, in order."""
    shas = []
    seen = set()
    for pr in pulls:
        updated = parse_time(pr.get("updated_at"))
        sha = (pr.get("head") or {}).get("sha")
        if sha and updated is not None and start <= updated < end and sha not in seen:
            seen.add(sha)
            shas.append(sha)
    return shas


def round_robin_shas(heads, pr_commits, default_commits):
    """Interleave the three SHA sources, deduplicated, in that order.

    A later cap then drops the tail of every source in turn, so PR runs
    are not the first to go.
    """
    out = []
    seen = set()
    sources = [list(heads), list(pr_commits), list(default_commits)]
    for rank in range(max((len(src) for src in sources), default=0)):
        for src in sources:
            if rank < len(src) and src[rank] not in seen:
                seen.add(src[rank])
                out.append(src[rank])
    return out


def prs_to_scan(pulls, start, end):
    """PRs that can own commits pushed in [start, end).

    Needs activity on or after `start` (updated_at, so a PR touched after
    the window still counts) and creation before `end`.
    """
    chosen = []
    for pr in pulls:
        updated = parse_time(pr.get("updated_at"))
        created = parse_time(pr.get("created_at"))
        if pr.get("number") is None or updated is None or updated < start:
            continue
        if created is not None and created >= end:
            continue
        chosen.append(pr)
    return chosen


def commits_in_window(commits, start, end):
    """Commit SHAs whose committer date falls in [start, end), deduped."""
    shas = []
    seen = set()
    for commit in commits:
        detail = commit.get("commit") or {}
        when = parse_time((detail.get("committer") or {}).get("date")
                          or (detail.get("author") or {}).get("date"))
        sha = commit.get("sha")
        if sha and when is not None and start <= when < end and sha not in seen:
            seen.add(sha)
            shas.append(sha)
    return shas


class Api:
    """gh api reader with an API-call counter and wall-clock deadline."""

    def __init__(self, max_calls=900, budget_minutes=25, now=None):
        self.max_calls = max_calls
        self.budget_minutes = budget_minutes
        self.started = time.monotonic() if now is None else now
        self.calls = 0
        self.repo_limit = None
        self.repo_start = 0

    def begin_repo(self, limit):
        """Start a repo with `limit` calls of its own."""
        self.repo_limit = limit
        self.repo_start = self.calls

    @property
    def repo_calls(self):
        return self.calls - self.repo_start

    def get(self, path):
        if self.repo_limit is not None and self.repo_calls >= self.repo_limit:
            raise RepoShareExhausted(
                f"per-repo API share used ({self.repo_limit} calls)")
        if self.calls >= self.max_calls:
            raise BudgetExhausted(f"API call cap reached ({self.max_calls})")
        if time.monotonic() - self.started > self.budget_minutes * 60:
            raise BudgetExhausted(f"time cap reached ({self.budget_minutes} min)")
        self.calls += 1
        try:
            result = subprocess.run(["gh", "api", path],
                                    capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as err:
            raise ReadError(f"gh api {path}: {err}") from err
        if result.returncode != 0:
            if "rate limit" in (result.stderr or "").lower():
                raise BudgetExhausted(
                    f"GitHub API rate limit hit: {result.stderr.strip()}")
            raise ReadError(f"gh api {path}: {result.stderr.strip() or 'failed'}")
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as err:
            raise ReadError(f"gh api {path}: invalid JSON: {err}") from err

    def pages(self, path, key=None):
        """GET every page of a list endpoint; key indexes object responses."""
        items = []
        page = 1
        while True:
            sep = "&" if "?" in path else "?"
            try:
                data = self.get(f"{path}{sep}per_page={PER_PAGE}&page={page}")
            except BudgetExhausted as err:
                err.partial = items
                raise
            if key:
                if not isinstance(data, dict):
                    raise ReadError(f"gh api {path}: expected an object")
                batch = data.get(key, [])
            else:
                batch = data
            if not isinstance(batch, list):
                raise ReadError(f"gh api {path}: expected a list")
            items.extend(batch)
            if len(batch) < PER_PAGE:
                return items
            page += 1

    def list_commits(self, org, repo, branch, start, end):
        since = urllib.parse.quote(start.strftime("%Y-%m-%dT%H:%M:%SZ"))
        until = urllib.parse.quote((end - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        path = (f"repos/{org}/{repo}/commits?sha={urllib.parse.quote(branch)}"
                f"&since={since}&until={until}")
        return self.pages(path)

    def list_pulls(self, org, repo, start, max_pages=None):
        """Recent PRs, newest update first; stop once a page predates start.

        A cap hit (or `max_pages` reached before the list ends) raises
        BudgetExhausted with the PRs read so far in `.partial`.
        """
        pulls = []
        page = 1
        while True:
            try:
                data = self.get(
                    f"repos/{org}/{repo}/pulls?state=all&sort=updated"
                    f"&direction=desc&per_page={PER_PAGE}&page={page}")
            except BudgetExhausted as err:
                err.partial = pulls
                raise
            if not isinstance(data, list):
                raise ReadError(f"gh api pulls for {org}/{repo}: expected a list")
            pulls.extend(data)
            if len(data) < PER_PAGE:
                return pulls
            oldest = parse_time(data[-1].get("updated_at"))
            if oldest is not None and oldest < start:
                return pulls
            if max_pages is not None and page >= max_pages:
                err = RepoShareExhausted(
                    f"PR listing stopped after {page} pages (a quarter of "
                    "the repo share)")
                err.partial = pulls
                raise err
            page += 1

    def pr_commits(self, org, repo, number):
        return self.pages(f"repos/{org}/{repo}/pulls/{int(number)}/commits")

    def check_runs(self, org, repo, sha):
        """All check runs of a commit, reruns included (filter=all)."""
        return self.pages(
            f"repos/{org}/{repo}/commits/{urllib.parse.quote(sha)}"
            "/check-runs?filter=all",
            key="check_runs")


def collect_repo(api, org, repo, start, end, max_commits_per_repo=400):
    """{info, checks} for one repo.

    Raises ReadError when the repo or its commit/PR lists cannot be read.
    A later failure keeps what was collected: an unreadable PR or commit is
    recorded in info["read_errors"], and an exhausted API/time cap in
    info["budget_exhausted"] (`share_exhausted` when it was this repo's
    share). A cap hit while listing commits or PRs keeps what the listing
    read so far and the SHA phase still runs with the budget left. PR
    listing stops at a quarter of the repo share and PR scanning at half,
    leaving the rest for check runs.
    """
    info = {
        "default_branch": None,
        "commits_listed": 0,
        "prs_scanned": 0,
        "prs_skipped": 0,
        "pr_heads_in_window": 0,
        "shas_to_check": 0,
        "shas_checked": 0,
        "check_runs": 0,
        "commits_capped": False,
        "budget_exhausted": None,
        "share_exhausted": False,
        "read_errors": [],
    }

    def note_budget(err):
        # The first error wins, except that a global cap outranks a share
        # hit: it must stop the run, not just this repo.
        share = isinstance(err, RepoShareExhausted)
        if info["budget_exhausted"] is None or (
                info["share_exhausted"] and not share):
            info["budget_exhausted"] = str(err)
            info["share_exhausted"] = share

    checks = []
    seen_checks = set()
    try:
        meta = api.get(f"repos/{org}/{repo}")
        branch = meta.get("default_branch") or "main"
        info["default_branch"] = branch
        try:
            commits = api.list_commits(org, repo, branch, start, end)
        except BudgetExhausted as err:
            note_budget(err)
            commits = err.partial or []
        info["commits_listed"] = len(commits)
        pr_pages = (max(1, api.repo_limit // 4)
                    if api.repo_limit is not None else None)
        try:
            pulls = api.list_pulls(org, repo, start, max_pages=pr_pages)
        except BudgetExhausted as err:
            note_budget(err)
            pulls = err.partial or []
        default_shas = commits_in_window(commits, start, end)
        pr_shas = []
        # PRs updated in the window first: later-updated ones are scanned
        # only if the share allows.
        prs = sorted(prs_to_scan(pulls, start, end),
                     key=lambda pr: parse_time(pr.get("updated_at")) >= end)
        for pr in prs:
            if (api.repo_limit is not None
                    and api.repo_calls >= api.repo_limit // 2):
                break
            try:
                pr_commits = api.pr_commits(org, repo, pr["number"])
            except ReadError as err:
                info["read_errors"].append(str(err))
                info["prs_scanned"] += 1
                continue
            except BudgetExhausted as err:
                note_budget(err)
                break
            info["prs_scanned"] += 1
            pr_shas.extend(commits_in_window(pr_commits, start, end))
        info["prs_skipped"] = len(prs) - info["prs_scanned"]
        heads = pr_head_shas(pulls, start, end)
        info["pr_heads_in_window"] = len(heads)
        shas = round_robin_shas(heads, pr_shas, default_shas)
        selected = shas[:max_commits_per_repo] if max_commits_per_repo > 0 else shas
        info["shas_to_check"] = len(shas)
        info["commits_capped"] = len(selected) < len(shas)
        for sha in selected:
            try:
                runs = api.check_runs(org, repo, sha)
            except ReadError as err:
                info["read_errors"].append(str(err))
                continue
            info["shas_checked"] += 1
            for check in runs:
                if not is_pac_check(check):
                    continue
                key = check.get("id")
                if key is None:
                    key = (sha, check.get("name"), check.get("started_at"))
                if key in seen_checks:
                    continue
                seen_checks.add(key)
                checks.append(check)
    except BudgetExhausted as err:
        note_budget(err)
    info["check_runs"] = len(checks)
    return {"info": info, "checks": checks}


def fmt_share(value):
    return "-" if value is None else f"{value * 100:.1f}%"


def fmt_num(value):
    return "-" if value is None else f"{value:g}"


def markdown(summary):
    """Markdown report for GITHUB_STEP_SUMMARY or --markdown."""
    lines = [
        "# PaC check-run measurement",
        "",
        f"Window: {summary['since']}..{summary['until']} UTC (inclusive); "
        f"generated {summary['generated_at']}.",
        "",
        "Only PaC runs that report to GitHub are counted; hand-made "
        "PipelineRuns are excluded. Concurrency is a proxy from check-run "
        "overlap, not the cluster's running count. PR runs are a lower bound: "
        "only commits dated in the window (or a PR head updated in it) are read.",
        "",
        "| window | finished | succeeded share | timeout share | cancelled "
        "| median / p90 duration (min) | peak / mean in progress |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label, stats in summary["windows"].items():
        lines.append(
            f"| {label} | {stats['finished']} | {fmt_share(stats['succeeded_share'])} "
            f"| {fmt_share(stats['timeout_share'])} | {stats['cancelled']} "
            f"| {fmt_num(stats['median_duration_min'])} / "
            f"{fmt_num(stats['p90_duration_min'])} "
            f"| {stats['peak_in_progress']} / {stats['mean_in_progress']} |")
    covered = summary.get("aggregate_repos")
    requested = summary.get("repos_requested")
    if covered is not None and requested is not None and covered != requested:
        lines += ["", f"Totals cover {len(covered)} of {len(requested)} repos "
                  f"({', '.join(covered) or 'none'}); the rest were unreadable "
                  "or not attempted."]
    for repo, data in summary["repos"].items():
        lines += ["", f"## {repo}", ""]
        if data.get("error"):
            lines.append(f"ERROR: {data['error']}")
            continue
        info = data["info"]
        lines.append(
            f"branch {info['default_branch']}; commits listed "
            f"{info['commits_listed']}; PR heads {info['pr_heads_in_window']}; "
            f"SHAs checked {info['shas_checked']}/{info['shas_to_check']}"
            + (" (capped)" if info["commits_capped"] else "")
            + f"; PaC check runs {info['check_runs']}; unfinished in progress "
            + ", ".join(f"{label} {stats['unfinished_in_progress']}"
                        for label, stats in data["windows"].items())
            + ".")
        if info.get("prs_skipped"):
            lines += ["", f"PRs not scanned (API share): {info['prs_skipped']}."]
        if info.get("budget_exhausted"):
            lines += ["", f"INCOMPLETE: {info['budget_exhausted']}."]
        for err in info.get("read_errors", [])[:5]:
            lines += ["", f"READ ERROR: {err}"]
        lines += [
            "",
            "| window | finished | succeeded share | timeout share | cancelled "
            "| median / p90 duration (min) | peak / mean in progress |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for label, stats in data["windows"].items():
            lines.append(
                f"| {label} | {stats['finished']} "
                f"| {fmt_share(stats['succeeded_share'])} "
                f"| {fmt_share(stats['timeout_share'])} | {stats['cancelled']} "
                f"| {fmt_num(stats['median_duration_min'])} / "
                f"{fmt_num(stats['p90_duration_min'])} "
                f"| {stats['peak_in_progress']} / {stats['mean_in_progress']} |")
    if summary.get("not_attempted"):
        lines += ["", "Not attempted (cap reached): "
                  + ", ".join(summary["not_attempted"]) + "."]
    lines += [
        "",
        f"API calls: {summary['api_calls']}. Partial: {summary['partial']}"
        + (f" ({summary['partial_reason']})" if summary.get("partial_reason") else "")
        + ".",
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    ap = Parser(description=__doc__.splitlines()[0])
    ap.add_argument("--repos", default=DEFAULT_REPOS,
                    help="comma-separated repos under the org")
    ap.add_argument("--since", required=True, metavar="YYYY-MM-DD",
                    help="first UTC date, inclusive")
    ap.add_argument("--until", required=True, metavar="YYYY-MM-DD",
                    help="last UTC date, inclusive")
    ap.add_argument("--split", metavar="ISO-8601",
                    help="UTC timestamp dividing the window into before/after")
    ap.add_argument("--out", metavar="JSON", help="write the full JSON report")
    ap.add_argument("--markdown", metavar="MD", help="write the Markdown report")
    ap.add_argument("--org", default="tuna-os")
    ap.add_argument("--max-api-calls", type=int, default=900,
                    help="API call cap, shared evenly across repos (default "
                         "900, under the 1,000/hour github.token limit)")
    ap.add_argument("--time-budget-min", type=float, default=25,
                    help="wall-clock cap in minutes (default 25)")
    ap.add_argument("--max-commits-per-repo", type=int, default=400,
                    help="SHA fan-out cap per repo (default 400); PR heads, "
                         "PR commits and default-branch commits are taken "
                         "round-robin")
    args = ap.parse_args(argv)
    repos = [r.strip() for r in args.repos.split(",") if r.strip()]
    for name in [args.org, *repos]:
        if not valid_name(name):
            ap.error(f"invalid org or repo name: {name!r}")
    if not repos:
        ap.error("--repos is empty")
    try:
        windows = make_windows(args.since, args.until, args.split)
    except ValueError as err:
        ap.error(str(err))
    start, end = windows[0][1], windows[-1][2]
    api = Api(max_calls=args.max_api_calls, budget_minutes=args.time_budget_min)
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "org": args.org,
        "since": args.since,
        "until": args.until,
        "split": args.split,
        "source": "GitHub check runs (PaC); no cluster data",
        "windows": {},
        "repos": {},
        "api_calls": 0,
        "partial": False,
    }
    all_checks = []
    errors = []
    not_attempted = []
    partial_reason = None
    readable = 0
    readable_repos = []
    share_hit = False
    for index, repo in enumerate(repos):
        if partial_reason == "API/time cap":
            not_attempted.append(repo)
            continue
        api.begin_repo(max(0, args.max_api_calls - api.calls) // (len(repos) - index))
        try:
            result = collect_repo(api, args.org, repo, start, end,
                                  args.max_commits_per_repo)
        except ReadError as err:
            errors.append(str(err))
            summary["repos"][repo] = {"error": str(err)}
            continue
        info = result["info"]
        if info["default_branch"] is not None:
            readable += 1
            readable_repos.append(repo)
        all_checks.extend(result["checks"])
        summary["repos"][repo] = {
            "info": info,
            "windows": {label: summarize_checks(result["checks"], ws, we)
                        for label, ws, we in windows},
        }
        if info["budget_exhausted"]:
            errors.append(f"{repo}: {info['budget_exhausted']}")
            if info["share_exhausted"]:
                share_hit = True
            else:
                partial_reason = "API/time cap"
        if info["prs_skipped"]:
            errors.append(f"{repo}: {info['prs_skipped']} PRs not scanned "
                          "(API share)")
            share_hit = True
        errors.extend(info["read_errors"])
    summary["windows"] = {label: summarize_checks(all_checks, ws, we)
                          for label, ws, we in windows}
    summary["api_calls"] = api.calls
    summary["repos_requested"] = repos
    summary["aggregate_repos"] = readable_repos
    if not_attempted:
        summary["not_attempted"] = not_attempted
        errors.append("not attempted: " + ", ".join(not_attempted))
    if share_hit:
        partial_reason = partial_reason or "per-repo API share"
    capped = [repo for repo, data in summary["repos"].items()
              if data.get("info", {}).get("commits_capped")]
    if capped:
        summary["capped_repos"] = capped
        errors.append("SHA cap reached in: " + ", ".join(capped))
        partial_reason = partial_reason or "SHA cap"
    summary["repos_read"] = readable
    if errors:
        summary["partial"] = True
        summary["partial_reason"] = partial_reason or "repo read errors"
        summary["errors"] = errors
    if args.out:
        with open(args.out, "w") as handle:
            handle.write(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    report = markdown(summary)
    if args.markdown:
        with open(args.markdown, "w") as handle:
            handle.write(report)
    print(report)
    if readable == 0:
        print("pac-checks-measure: no repo could be read; this is not a "
              "measurement", file=sys.stderr)
        return EXIT_PARTIAL
    if errors:
        print(f"pac-checks-measure: {summary['partial_reason']}; "
              "results are partial", file=sys.stderr)
        return EXIT_PARTIAL
    return 0


if __name__ == "__main__":
    sys.exit(main())
