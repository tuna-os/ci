import importlib.util, pathlib, unittest

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "wait-audit.py"
_s = importlib.util.spec_from_file_location("wait_audit", _p)
wa = importlib.util.module_from_spec(_s)
_s.loader.exec_module(wa)

POLL = """\
name: ci
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - run: make
  wait:
    runs-on: ubuntu-latest
    steps:
      - name: Wait for check
        run: |
          while true; do
            s=$(gh api repos/o/r/commits/$SHA/check-runs --jq '.check_runs[0].status')
            [ "$s" = completed ] && break
            sleep 30
          done
"""

NEEDS = """\
name: ci
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - run: make
  post:
    needs: build
    runs-on: ubuntu-latest
    steps:
      - run: echo done
"""

UPLOADS = """\
name: ev
on: push
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/upload-artifact@v4
        with:
          name: logs
          path: out/log.txt
      - uses: actions/upload-artifact@v4
        with:
          name: image
          path: |
            out/disk.raw.zst
            out/x.txt
          compression-level: 0
      - run: echo after
"""

MULTI = """\
on: push
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/upload-artifact@v4
        with:
          name: ev
          path: |
            out/log.txt
            out/disk.raw.zst
      - uses: actions/upload-artifact@v4
        with:
          name: lst
          path:
            - out/log.txt
            - out/b.tar.gz
      - uses: actions/upload-artifact@v4
        with:
          name: plain
          path:
            - out/log.txt
"""


class WaitAudit(unittest.TestCase):
    def test_multiline_and_list_paths(self):
        u = wa.audit(MULTI)["uploads"]
        self.assertEqual([x["compressed_path"] for x in u], [True, True, False])
        self.assertNotIn("- ", u[1]["path"])

    def test_polling_flagged(self):
        r = wa.audit(POLL)
        self.assertEqual([p["job"] for p in r["polling"]], ["wait"])
        self.assertFalse(r["polling"][0]["has_needs"])

    def test_needs_not_flagged(self):
        r = wa.audit(NEEDS)
        self.assertEqual(r["polling"], [])
        self.assertTrue(wa.has_needs(wa.split_jobs(NEEDS)["post"]))

    def test_named_wait_step_flagged(self):
        self.assertTrue(wa.is_wait_polling("    steps:\n      - name: Wait for check\n        run: x"))

    def test_upload_compression_level(self):
        u = wa.audit(UPLOADS)["uploads"]
        self.assertEqual(len(u), 2)
        self.assertIsNone(u[0]["compression_level"])
        self.assertEqual(u[1]["compression_level"], 0)

    def test_compressed_path_detection(self):
        u = wa.audit(UPLOADS)["uploads"]
        self.assertFalse(u[0]["compressed_path"])
        self.assertTrue(u[1]["compressed_path"])
        for p in ("a.tar.gz", "x.zip", "i.oci", "d.img", "b.xz", "c.tar"):
            self.assertTrue(wa.looks_compressed(p), p)
        self.assertFalse(wa.looks_compressed("out/log.txt"))

    def test_summary(self):
        s = wa.summarize([wa.audit(t) for t in (POLL, NEEDS, UPLOADS)])
        self.assertEqual(s["polling_jobs"], 1)
        self.assertEqual(s["uploads"], 2)
        self.assertEqual(s["with_compression_level"], 1)
        self.assertEqual(s["compressed_paths"], 1)
        self.assertEqual(s["compressed_without_level_0"], 0)


if __name__ == "__main__":
    unittest.main()
