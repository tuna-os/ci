import http.client, importlib.util, io, json, pathlib, ssl, subprocess, unittest, urllib.error, urllib.request
from unittest import mock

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

    def test_fetch_falls_back_to_rest_when_gh_fails(self):
        class FakeResp:
            def __init__(self, body, link=""):
                self._body = body.encode("utf-8")
                self.headers = {"Link": link} if link else {}

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        p1 = FakeResp(
            json.dumps(PAGE1),
            '<https://api.github.com/repos/o/r/actions/caches?per_page=100&page=2>; rel="next"',
        )
        p2 = FakeResp(json.dumps(PAGE2))
        err = subprocess.CalledProcessError(4, ["gh"], stderr="not logged in")
        with mock.patch.object(ca.subprocess, "run", side_effect=err), \
                mock.patch.object(ca.urllib.request, "urlopen", side_effect=[p1, p2]) as m:
            got = ca.fetch("o/r")
        self.assertEqual(len(got), 6)
        self.assertEqual(m.call_count, 2)

    def test_fetch_raises_when_both_gh_and_rest_fail(self):
        gh_err = subprocess.CalledProcessError(4, ["gh"], stderr="not logged in")
        rest_err = urllib.error.URLError("offline")
        with mock.patch.object(ca.subprocess, "run", side_effect=gh_err), \
                mock.patch.object(ca.urllib.request, "urlopen", side_effect=rest_err):
            with self.assertRaises(subprocess.CalledProcessError):
                ca.fetch("o/r")

    def test_fetch_raises_called_process_error_on_rest_timeout(self):
        class TimeoutResp:
            headers = {}

            def read(self):
                raise TimeoutError("timed out")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        gh_err = subprocess.CalledProcessError(4, ["gh"], stderr="not logged in")
        with mock.patch.object(ca.subprocess, "run", side_effect=gh_err), \
                mock.patch.object(ca.urllib.request, "urlopen", return_value=TimeoutResp()):
            with self.assertRaises(subprocess.CalledProcessError) as ctx:
                ca.fetch("o/r")
        self.assertIn("REST fallback", ctx.exception.stderr)

    def test_fetch_raises_called_process_error_on_rest_invalid_json(self):
        class HtmlResp:
            headers = {}

            def read(self):
                return b"<html>proxy error</html>"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        gh_err = subprocess.CalledProcessError(4, ["gh"], stderr="not logged in")
        with mock.patch.object(ca.subprocess, "run", side_effect=gh_err), \
                mock.patch.object(ca.urllib.request, "urlopen", return_value=HtmlResp()):
            with self.assertRaises(subprocess.CalledProcessError) as ctx:
                ca.fetch("o/r")
        self.assertIn("REST fallback", ctx.exception.stderr)

    def test_main_continues_after_rest_json_error(self):
        class Resp:
            def __init__(self, body):
                self._body = body
                self.headers = {}

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        gh_err = subprocess.CalledProcessError(4, ["gh"], stderr="not logged in")
        r1 = Resp(b"<html>bad gateway</html>")
        r2 = Resp(json.dumps(PAGE1).encode("utf-8"))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(ca.subprocess, "run", side_effect=gh_err), \
                mock.patch.object(ca.urllib.request, "urlopen", side_effect=[r1, r2]), \
                mock.patch.object(ca.sys, "stdout", out), \
                mock.patch.object(ca.sys, "stderr", err):
            rc = ca.main(["--repo", "o/bad", "--repo", "o/good"])
        self.assertEqual(rc, 1)
        self.assertIn("## o/bad: gh failed:", err.getvalue())
        self.assertIn("## o/good:", out.getvalue())

    @staticmethod
    def _resp(body=b"", exc=None):
        class Resp:
            headers = {}

            def read(self):
                if exc is not None:
                    raise exc
                return body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        return Resp()

    def test_fetch_raises_called_process_error_on_rest_socket_errors(self):
        gh_err = subprocess.CalledProcessError(4, ["gh"], stderr="not logged in")
        cases = [
            ConnectionResetError("connection reset by peer"),
            BrokenPipeError("broken pipe"),
            ConnectionAbortedError("connection aborted"),
            ssl.SSLError("unexpected EOF"),
            http.client.IncompleteRead(b"partial"),
        ]
        for exc in cases:
            with self.subTest(exc=type(exc).__name__):
                with mock.patch.object(ca.subprocess, "run", side_effect=gh_err), \
                        mock.patch.object(ca.urllib.request, "urlopen", return_value=self._resp(exc=exc)):
                    with self.assertRaises(subprocess.CalledProcessError) as ctx:
                        ca.fetch("o/r")
                self.assertIn("REST fallback", ctx.exception.stderr)

    def test_main_continues_after_rest_connection_reset(self):
        gh_err = subprocess.CalledProcessError(4, ["gh"], stderr="not logged in")
        r1 = self._resp(exc=ConnectionResetError("reset by peer"))
        r2 = self._resp(body=json.dumps(PAGE1).encode("utf-8"))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(ca.subprocess, "run", side_effect=gh_err), \
                mock.patch.object(ca.urllib.request, "urlopen", side_effect=[r1, r2]), \
                mock.patch.object(ca.sys, "stdout", out), \
                mock.patch.object(ca.sys, "stderr", err):
            rc = ca.main(["--repo", "o/bad", "--repo", "o/good"])
        self.assertEqual(rc, 1)
        self.assertIn("## o/bad: gh failed:", err.getvalue())
        self.assertIn("## o/good:", out.getvalue())

    def test_fetch_falls_back_to_rest_when_gh_raises_os_error(self):
        r = self._resp(body=json.dumps(PAGE1).encode("utf-8"))
        with mock.patch.object(ca.subprocess, "run", side_effect=PermissionError("denied")), \
                mock.patch.object(ca.urllib.request, "urlopen", return_value=r):
            got = ca.fetch("o/r")
        self.assertEqual(len(got), 4)


if __name__ == "__main__":
    unittest.main()
