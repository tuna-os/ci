import importlib.util, json, pathlib, unittest

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "cache-audit.py"
_s = importlib.util.spec_from_file_location("cache_audit", _p)
ca = importlib.util.module_from_spec(_s)
_s.loader.exec_module(ca)

MB = 1_000_000


def c(i, key, ref, mb):
    return {"id": i, "ref": ref, "key": key, "version": "v",
            "size_in_bytes": mb * MB,
            "created_at": "2026-12-18T00:00:00Z",
            "last_accessed_at": "2026-12-18T00:00:00Z"}


PAGE1 = {"total_count": 6, "actions_caches": [
    # same key across refs
    c(1, "nuget-Windows-a1b2c3d4e5f6", "refs/heads/main", 950),
    c(2, "nuget-Windows-a1b2c3d4e5f6", "refs/pull/7/merge", 950),
    # run-id suffixed gradle duplicates
    c(3, "gradle-setup-java-1234567890", "refs/heads/main", 1200),
    c(4, "gradle-setup-java-1234567899", "refs/heads/feat-x", 1200),
]}
PAGE2 = {"total_count": 6, "actions_caches": [
    # distinct per-job rust-cache keys: must not be duplicates
    c(5, "v0-rust-check-0123456789abcdef", "refs/heads/main", 700),
    c(6, "v0-rust-journey-0123456789abcdef", "refs/heads/main", 900),
]}
RAW = json.dumps(PAGE1) + "\n" + json.dumps(PAGE2)


class CacheAudit(unittest.TestCase):
    def setUp(self):
        self.caches = ca.parse_caches(RAW)

    def test_paginated_parse(self):
        self.assertEqual(len(self.caches), 6)

    def test_totals(self):
        s = ca.summarize(self.caches, top=2)
        self.assertEqual(s["count"], 6)
        self.assertEqual(s["total_bytes"], 5900 * MB)
        self.assertEqual(s["by_ref"]["refs/heads/main"], 3750 * MB)
        self.assertEqual(s["biggest"][0][2], 1200 * MB)
        self.assertEqual(len(s["biggest"]), 2)

    def test_duplicates(self):
        g = {x["key"]: x for x in ca.duplicate_groups(self.caches)}
        self.assertEqual(set(g), {"nuget-windows", "gradle-setup-java"})
        self.assertEqual(g["nuget-windows"]["saving"], 950 * MB)
        self.assertEqual(g["gradle-setup-java"]["saving"], 1200 * MB)
        self.assertEqual(g["nuget-windows"]["count"], 2)

    def test_rust_per_job_not_flagged(self):
        keys = [x["key"] for x in ca.duplicate_groups(self.caches)]
        self.assertFalse(any("rust" in k for k in keys))

    def test_ref_suffix_stripped(self):
        a = ca.normalize_key("node-cache-feat-x", "refs/heads/feat-x")
        b = ca.normalize_key("node-cache-other", "refs/heads/other")
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
