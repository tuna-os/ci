import contextlib, importlib.util, io, json, pathlib, subprocess, sys, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
_p = ROOT / "scripts" / "org-drift-check.py"
CONFIG = ROOT / "config" / "org-settings.expected.json"
_s = importlib.util.spec_from_file_location("org_drift_check", _p)
odc = importlib.util.module_from_spec(_s)
_s.loader.exec_module(odc)

ORG = odc.ORG
FORK = f"orgs/{ORG}/actions/permissions/fork-pr-contributor-approval"
RULESETS = f"orgs/{ORG}/rulesets?per_page=100"
REPOS = ["tuna-os/tunaOS", "tuna-os/tuna-desktop", "tuna-os/iso-builder",
         "tuna-os/ci", "tuna-os/bst-ci"]


def good_responses():
    groups = [{"name": n, "id": i, "visibility": "selected"}
              for i, n in enumerate(odc.EXPECTED_GROUPS, 1)]
    r = {f"orgs/{ORG}/actions/runner-groups?per_page=100":
         {"runner_groups": groups},
         f"orgs/{ORG}/actions/permissions": {"allowed_actions": "all"},
         f"orgs/{ORG}/actions/permissions/workflow":
         {"default_workflow_permissions": "read"},
         FORK: {"approval_policy": odc.EXPECTED_FORK_APPROVAL},
         RULESETS: []}
    for i, n in enumerate(odc.EXPECTED_GROUPS, 1):
        r[f"orgs/{ORG}/actions/runner-groups/{i}/repositories?per_page=100"] = {
            "repositories": [{"full_name": x} for x in odc.EXPECTED_GROUPS[n]]}
    return r


def run_main(overrides=None, argv=(), want_calls=False):
    resp = good_responses()
    resp.update(overrides or {})
    calls = []

    def fake(path):
        calls.append(path)
        v = resp.get(path, ("ERR", "HTTP 404"))
        if isinstance(v, tuple):
            return None, v[1]
        return v, None

    old, odc.gh = odc.gh, fake
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            code = odc.main(argv) if argv else odc.main()
    finally:
        odc.gh = old
    return (code, buf.getvalue(), calls) if want_calls else (code, buf.getvalue())


class ForkApproval(unittest.TestCase):
    def test_match(self):
        code, out = run_main({})
        self.assertEqual(code, 0)
        self.assertIn("approval_policy=all_external_contributors matches", out)

    def test_mismatch_is_drift(self):
        code, out = run_main({FORK: {"approval_policy": "first_time_contributors"}})
        self.assertEqual(code, 1)
        self.assertIn("fork-PR approval_policy=first_time_contributors", out)

    def test_unreadable_is_note_not_drift(self):
        code, out = run_main({FORK: ("ERR", "HTTP 404")})
        self.assertEqual(code, 0)
        self.assertIn("fork-PR approval policy unreadable: HTTP 404", out)
        self.assertIn("verify in org settings", out)

    def test_missing_field_is_unreadable(self):
        code, out = run_main({FORK: {}})
        self.assertEqual(code, 0)
        self.assertIn("no approval_policy field", out)


class Rulesets(unittest.TestCase):
    def test_empty(self):
        code, out = run_main({RULESETS: []})
        self.assertEqual(code, 0)
        self.assertIn("org rulesets: none", out)

    def test_listed_never_drift(self):
        code, out = run_main({RULESETS: [
            {"name": "main-protect", "target": "branch", "enforcement": "active"}]})
        self.assertEqual(code, 0)
        self.assertIn("org ruleset main-protect target=branch enforcement=active", out)

    def test_unreadable(self):
        code, out = run_main({RULESETS: ("ERR", "HTTP 403")})
        self.assertEqual(code, 0)
        self.assertIn("org rulesets unreadable: HTTP 403", out)


class RunnerGroupsUnreadable(unittest.TestCase):
    GROUPS = f"orgs/{ORG}/actions/runner-groups?per_page=100"

    def test_403_still_runs_other_checks_returns_2(self):
        code, out = run_main({
            self.GROUPS: ("ERR", "HTTP 403"),
            RULESETS: [{"name": "main-protect", "target": "branch",
                        "enforcement": "active"}]})
        self.assertEqual(code, 2)
        self.assertIn("approval_policy=all_external_contributors matches", out)
        self.assertIn("allowed_actions=all", out)
        self.assertIn("org ruleset main-protect target=branch enforcement=active", out)
        self.assertIn("FAIL:", out)
        self.assertIn("runner groups unreadable: HTTP 403", out)
        self.assertIn("Self-hosted runners (read)", out)

    def test_unreadable_plus_drift_returns_2_and_prints_both(self):
        code, out = run_main({
            self.GROUPS: ("ERR", "HTTP 403"),
            FORK: {"approval_policy": "first_time_contributors"}})
        self.assertEqual(code, 2)
        self.assertIn("DRIFT:", out)
        self.assertIn("fork-PR approval_policy=first_time_contributors", out)
        self.assertIn("FAIL:", out)
        self.assertIn("runner groups unreadable", out)
        self.assertNotIn("OK: no drift", out)


class ExpectedConfig(unittest.TestCase):
    def test_expected_file_loads(self):
        cfg = json.loads(CONFIG.read_text())
        self.assertEqual(cfg["org"], "tuna-os")
        self.assertEqual(cfg["default_workflow_permissions"], "read")
        self.assertEqual(cfg["fork_pr_approval"], "all_external_contributors")
        self.assertEqual(set(cfg["expected_groups"]), set(odc.EXPECTED_GROUPS))
        for name, repos in cfg["expected_groups"].items():
            self.assertEqual(set(repos), odc.EXPECTED_GROUPS[name])
        self.assertEqual(cfg["repos"], REPOS)
        self.assertEqual(odc.REPOS, REPOS)
        self.assertEqual(odc.EXPECTED_TOKEN_PERMS, "read")


class RepoRulesets(unittest.TestCase):
    def test_listed_ruleset_with_merge_queue_and_required_checks(self):
        repo = REPOS[0]
        overrides = {
            f"repos/{repo}/rulesets?per_page=100":
                [{"id": 7, "name": "main-protect", "target": "branch",
                  "enforcement": "active"}],
            f"repos/{repo}/rulesets/7": {
                "id": 7, "name": "main-protect", "target": "branch",
                "enforcement": "active",
                "rules": [
                    {"type": "merge_queue", "parameters": {}},
                    {"type": "required_status_checks", "parameters": {
                        "required_status_checks": [
                            {"context": "zeta"}, {"context": "alpha"}]}},
                ]},
        }
        code, out, _ = run_main(overrides, ["--repo-only"], want_calls=True)
        self.assertEqual(code, 0)
        self.assertIn(f"repo {repo} ruleset main-protect target=branch "
                      "enforcement=active merge_queue=True "
                      "required_checks=alpha,zeta", out)

    def test_unreadable_ruleset_endpoint(self):
        overrides = {
            f"repos/{REPOS[3]}/rulesets?per_page=100": ("ERR", "HTTP 403"),
            f"repos/{REPOS[0]}/rulesets?per_page=100":
                [{"id": 9, "name": "detail-403", "target": "branch",
                  "enforcement": "active"}],
            f"repos/{REPOS[0]}/rulesets/9": ("ERR", "HTTP 403"),
        }
        code, out, _ = run_main(overrides, ["--repo-only"], want_calls=True)
        self.assertEqual(code, 0)
        self.assertIn(f"repo {REPOS[3]} rulesets unreadable: HTTP 403", out)
        self.assertIn(f"repo {REPOS[0]} ruleset detail-403 unreadable: HTTP 403", out)

    def test_repo_only_makes_no_org_calls(self):
        overrides = {f"repos/{r}/rulesets?per_page=100": [] for r in REPOS}
        code, out, calls = run_main(overrides, ["--repo-only"], want_calls=True)
        self.assertEqual(code, 0)
        self.assertTrue(calls)
        self.assertFalse(any(c.startswith("orgs/") for c in calls), calls)
        self.assertIn(f"repo {REPOS[0]} rulesets: none", out)

    def test_help(self):
        r = subprocess.run([sys.executable, "-I", str(_p), "--help"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--repo-only", r.stdout)


if __name__ == "__main__":
    unittest.main()
