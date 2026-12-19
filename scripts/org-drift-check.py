#!/usr/bin/env python3
"""Org settings drift check (issue #5, lightweight — no Terraform).

Read-only audit of tuna-os org Actions settings vs the expected
policy below. Exit 1 (and print a diff) on drift so a scheduled
workflow fails visibly; never writes anything.

Expected policy (2026-12-17 review):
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
- Org rulesets (orgs/tuna-os/rulesets): reported only, never drift.
- Default GITHUB_TOKEN permissions: read (currently write —
  known drift, tracked in issue #5; flipping it is James's call
  because workflows may rely on write).
- allowed_actions / enabled_repositories reported for review.

Auth: needs a token with org admin read. The default
GITHUB_TOKEN in a workflow CANNOT read org runner groups or
org Actions permissions. In CI, set repo secret
ORG_DRIFT_TOKEN to a fine-grained PAT (org: administration
read, actions read) or GitHub App installation token with
those read permissions; the workflow passes it as GH_TOKEN.
Locally, the operator's `gh` auth works.
"""
import json, subprocess, sys

ORG = "tuna-os"
EXPECTED_GROUPS = {
    "tuna-ci-bihar": {"tuna-os/tunaOS", "tuna-os/ci",
                      "tuna-os/tuna-mail", "tuna-os/escape-hatch",
                      "tuna-os/spindle"},
    "tuna-desktop-karnataka": {"tuna-os/iso-builder",
                               "tuna-os/tuna-desktop",
                               "tuna-os/tunaOS"},
}
EXPECTED_TOKEN_PERMS = "read"  # known drift: currently write
EXPECTED_FORK_APPROVAL = "all_external_contributors"

def gh(path):
    r = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if r.returncode:
        return None, r.stderr.strip()
    return json.loads(r.stdout), None

def main():
    drift, notes = [], []
    groups, err = gh(f"orgs/{ORG}/actions/runner-groups?per_page=100")
    if groups is None:
        print(f"FAIL: cannot read runner groups: {err}\n"
              "Token likely lacks org admin read (see docstring).")
        return 2
    seen = {}
    for g in groups.get("runner_groups", []):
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
    for name in EXPECTED_GROUPS:
        if name not in seen:
            drift.append(f"expected runner group {name} missing")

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

    # Rulesets: report only, never drift.
    rs, err = gh(f"orgs/{ORG}/rulesets?per_page=100")
    if isinstance(rs, list):
        if not rs:
            notes.append("org rulesets: none")
        for r in rs:
            notes.append(f"org ruleset {r.get('name')} target={r.get('target')} "
                         f"enforcement={r.get('enforcement')}")
    else:
        notes.append(f"org rulesets unreadable: {err}")

    for n in notes:
        print(f"note: {n}")
    if drift:
        print("DRIFT:")
        for d in drift:
            print(f"  - {d}")
        return 1
    print("OK: no drift vs expected policy")
    return 0

if __name__ == "__main__":
    sys.exit(main())
