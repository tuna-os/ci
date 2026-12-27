#!/usr/bin/env python3
"""Org settings drift check (issue #5, lightweight — no Terraform).

Read-only audit of tuna-os org Actions settings vs the expected
policy in config/org-settings.expected.json. Exit 1 (and print a
diff) on drift, 2 on an unreadable required check so a scheduled workflow fails visibly; never writes
anything.

Expected policy (2026-12-17 review, versioned in
config/org-settings.expected.json):
- Runner groups: Default (all) holds NO scale sets we control;
  tuna-ci-bihar selected to exactly the 5 trusted repos;
  tuna-desktop-karnataka selected to iso-builder/tuna-desktop/
  tunaOS (legacy karnataka lane, audited here until revived or
  pruned — see STATUS.md).
- Fork PR workflow approval: all_external_contributors, read from
  orgs/tuna-os/actions/permissions/fork-pr-contributor-approval and
  asserted (drift on mismatch). If the endpoint is unreadable it is
  reported with a UI-verify note, never guessed. Unverified until a
  token-backed run.
- Org and per-repo rulesets: reported only, never drift. For each
  repo in config's repos list, repos/<repo>/rulesets?per_page=100
  and repos/<repo>/rulesets/<id> are read; prints name, target,
  enforcement, whether a merge_queue rule is present, and sorted
  required_status_checks contexts.
- Default GITHUB_TOKEN permissions: read (currently write —
  known drift, tracked in issue #5; flipping it is James's call
  because workflows may rely on write).
- allowed_actions / enabled_repositories reported for review.

--repo-only skips all org-level checks and runs only the report-only
repo section. It needs no org admin read, but a repo-scoped token (the
workflow default) probably cannot read other private repos' rulesets;
those become "unreadable" notes.

Exit codes: 0 OK, 1 drift, 2 a required check was unreadable (2 wins
over 1). An unreadable runner-groups call does not stop the run: it is
recorded as a failure, the runner-group comparison is skipped, and the
Actions permissions, workflow permissions, fork-PR approval and org
rulesets checks still run. Notes and DRIFT print first, then FAIL.

Auth: org-level checks need a token with org read access. The default
GITHUB_TOKEN in a workflow CANNOT read org runner groups or
org Actions permissions. In CI, set repo secret ORG_DRIFT_TOKEN to a
fine-grained PAT or GitHub App installation token with these read
permissions (names from GitHub's REST docs; unverified until a
token-backed run): organization "Self-hosted runners" (runner groups)
and "Administration" (org Actions permissions, rulesets); plus
repository "Administration" and "Metadata" for the repos in
config/org-settings.expected.json if per-repo rulesets should be
readable. The workflow passes the token as GH_TOKEN.
Locally, the operator's `gh` auth works.
"""
import argparse, json, pathlib, subprocess, sys

CONFIG = (pathlib.Path(__file__).resolve().parent.parent / "config"
          / "org-settings.expected.json")
with CONFIG.open() as f:
    _EXPECTED = json.load(f)

ORG = _EXPECTED["org"]
EXPECTED_GROUPS = {name: set(repos)
                   for name, repos in _EXPECTED["expected_groups"].items()}
EXPECTED_TOKEN_PERMS = _EXPECTED["default_workflow_permissions"]
EXPECTED_FORK_APPROVAL = _EXPECTED["fork_pr_approval"]
REPOS = list(_EXPECTED["repos"])

def gh(path):
    r = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if r.returncode:
        return None, r.stderr.strip()
    return json.loads(r.stdout), None

def org_checks(drift, notes, fails):
    groups, err = gh(f"orgs/{ORG}/actions/runner-groups?per_page=100")
    if groups is None:
        fails.append(f"runner groups unreadable: {err}; token needs org "
                     "Self-hosted runners (read)")
    seen = {}
    for g in (groups or {}).get("runner_groups", []):
        check_group(g, seen, drift, notes)
    if groups is not None:
        for name in EXPECTED_GROUPS:
            if name not in seen:
                drift.append(f"expected runner group {name} missing")
    org_policy_checks(drift, notes)

def check_group(g, seen, drift, notes):
    seen[g["name"]] = g
    if g["name"] in EXPECTED_GROUPS:
        if g["visibility"] != "selected":
            drift.append(f"group {g['name']}: visibility "
                         f"{g['visibility']} != selected")
        repos, err = gh(f"orgs/{ORG}/actions/runner-groups/"
                        f"{g['id']}/repositories?per_page=100")
        if repos is None:
            drift.append(f"group {g['name']}: repo list unreadable: {err}")
        else:
            actual = {r["full_name"] for r in repos.get("repositories", [])}
            if actual != EXPECTED_GROUPS[g["name"]]:
                drift.append(f"group {g['name']}: repos {sorted(actual)} "
                             f"!= expected {sorted(EXPECTED_GROUPS[g['name']])}")
    elif g["name"] != "Default":
        notes.append(f"unexpected runner group {g['name']} "
                     f"(visibility {g['visibility']}) — review")

def org_policy_checks(drift, notes):
    perms, err = gh(f"orgs/{ORG}/actions/permissions")
    if perms:
        notes.append(f"allowed_actions={perms.get('allowed_actions')} "
                     f"enabled_repositories={perms.get('enabled_repositories')} "
                     f"sha_pinning_required={perms.get('sha_pinning_required')}")
    else:
        notes.append(f"actions permissions unreadable: {err}")

    wf, err = gh(f"orgs/{ORG}/actions/permissions/workflow")
    if wf:
        actual = wf.get("default_workflow_permissions")
        if actual != EXPECTED_TOKEN_PERMS:
            drift.append(f"default_workflow_permissions={actual} "
                         f"!= {EXPECTED_TOKEN_PERMS} (known drift, issue #5)")
        notes.append(f"can_approve_pull_request_reviews="
                     f"{wf.get('can_approve_pull_request_reviews')}")
    else:
        notes.append(f"workflow permissions unreadable: {err}")

    # Fork-PR approval policy (org REST endpoint). Never guess: if
    # unreadable, say so and point at the UI.
    fp, err = gh(f"orgs/{ORG}/actions/permissions/fork-pr-contributor-approval")
    pol = fp.get("approval_policy") if isinstance(fp, dict) else None
    if pol is None:
        notes.append(f"fork-PR approval policy unreadable: {err or 'no approval_policy field'}; "
                     "verify in org settings (Actions > General > Fork pull "
                     "request workflows); target: require approval for all "
                     "outside collaborators")
    elif pol != EXPECTED_FORK_APPROVAL:
        drift.append(f"fork-PR approval_policy={pol} != {EXPECTED_FORK_APPROVAL}")
    else:
        notes.append(f"fork-PR approval_policy={pol} matches expected")

    # Org rulesets: report only, never drift.
    rs, err = gh(f"orgs/{ORG}/rulesets?per_page=100")
    if isinstance(rs, list):
        if not rs:
            notes.append("org rulesets: none")
        for r in rs:
            notes.append(f"org ruleset {r.get('name')} target={r.get('target')} "
                         f"enforcement={r.get('enforcement')}")
    else:
        notes.append(f"org rulesets unreadable: {err}")

def repo_checks(notes):
    # Per-repo rulesets, merge queue and required checks: report only,
    # never drift. A workflow's default GITHUB_TOKEN is scoped to its own
    # repo, so other private repos may come back unreadable (notes).
    for repo in REPOS:
        rs, err = gh(f"repos/{repo}/rulesets?per_page=100")
        if not isinstance(rs, list):
            notes.append(f"repo {repo} rulesets unreadable: {err}")
            continue
        if not rs:
            notes.append(f"repo {repo} rulesets: none")
        for r in rs:
            name, rid = r.get("name"), r.get("id")
            detail, err = gh(f"repos/{repo}/rulesets/{rid}")
            if not isinstance(detail, dict):
                notes.append(f"repo {repo} ruleset {name} unreadable: {err}")
                continue
            rules = detail.get("rules", [])
            merge_queue = any(rule.get("type") == "merge_queue"
                              for rule in rules)
            contexts = []
            for rule in rules:
                if rule.get("type") == "required_status_checks":
                    params = rule.get("parameters", {})
                    contexts = sorted(
                        c.get("context", "")
                        for c in params.get("required_status_checks", []))
                    break
            notes.append(f"repo {repo} ruleset {detail.get('name', name)} "
                         f"target={detail.get('target')} "
                         f"enforcement={detail.get('enforcement')} "
                         f"merge_queue={merge_queue} "
                         f"required_checks={','.join(contexts) or 'none'}")

def main(argv=()):
    parser = argparse.ArgumentParser(
        description="Read-only tuna-os org settings drift check")
    parser.add_argument("--repo-only", action="store_true",
                        help="skip org-level checks; report per-repo rulesets only")
    args = parser.parse_args(argv)

    drift, notes, fails = [], [], []
    if not args.repo_only:
        org_checks(drift, notes, fails)
    repo_checks(notes)

    for n in notes:
        print(f"note: {n}")
    if drift:
        print("DRIFT:")
        for d in drift:
            print(f"  - {d}")
    if fails:
        print("FAIL:")
        for f in fails:
            print(f"  - {f}")
        return 2
    if drift:
        return 1
    if not args.repo_only:
        print("OK: no drift vs expected policy")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
