import contextlib, importlib.util, io, pathlib, unittest

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "org-drift-check.py"
_s = importlib.util.spec_from_file_location("org_drift_check", _p)
odc = importlib.util.module_from_spec(_s)
_s.loader.exec_module(odc)

ORG = odc.ORG
FORK = f"orgs/{ORG}/actions/permissions/fork-pr-contributor-approval"
RULESETS = f"orgs/{ORG}/rulesets?per_page=100"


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


def run_main(overrides):
    resp = good_responses()
    resp.update(overrides)

    def fake(path):
        v = resp.get(path, ("ERR", "HTTP 404"))
        if isinstance(v, tuple):
            return None, v[1]
        return v, None

    old, odc.gh = odc.gh, fake
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            code = odc.main()
    finally:
        odc.gh = old
    return code, buf.getvalue()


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


if __name__ == "__main__":
    unittest.main()
