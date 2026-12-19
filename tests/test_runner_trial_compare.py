import importlib.util, json, pathlib, tempfile, unittest, io, contextlib

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "runner-trial-compare.py"
_s = importlib.util.spec_from_file_location("runner_trial_compare", _p)
rt = importlib.util.module_from_spec(_s)
_s.loader.exec_module(rt)


def job(name, created, started, completed, conclusion="success"):
    return {"name": name, "created_at": created, "started_at": started,
            "completed_at": completed, "conclusion": conclusion}


STD = [{"jobs": [job("build", "2026-12-19T10:00:00Z", "2026-12-19T10:00:10Z", "2026-12-19T10:40:00Z"),
                 job("lint", "2026-12-19T10:00:00Z", "2026-12-19T10:00:05Z", "2026-12-19T10:01:00Z")]},
       {"jobs": [job("build", "2026-12-19T11:00:00Z", "2026-12-19T11:00:30Z", "2026-12-19T11:50:00Z")]}]
BIG = [{"jobs": [job("build", "2026-12-19T12:00:00Z", "2026-12-19T12:01:00Z", "2026-12-19T12:21:00Z"),
                 job("skip", "2026-12-19T12:00:00Z", "2026-12-19T12:00:00Z", "2026-12-19T12:00:00Z", "skipped")]}]


class Compare(unittest.TestCase):
    def test_stats_filter_and_skip(self):
        self.assertEqual(len(rt.job_stats(STD[0])), 2)
        self.assertEqual(len(rt.job_stats(STD[0], "build")), 1)
        self.assertEqual(len(rt.job_stats(BIG[0])), 1)

    def test_summary_cost(self):
        s = rt.summarize(rt.job_stats(BIG[0]), 0.022)
        self.assertEqual((s["wall"], s["queue"], s["minutes"]), (1200, 60, 20))
        self.assertAlmostEqual(s["cost"], 0.44)

    def test_dir_cli(self):
        with tempfile.TemporaryDirectory() as d:
            for arm, ps in (("standard", STD), ("tuna-8core", BIG)):
                (pathlib.Path(d) / arm).mkdir()
                for i, p in enumerate(ps):
                    (pathlib.Path(d) / arm / f"{i}.json").write_text(json.dumps(p))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rt.main(["--dir", d, "--rate", "tuna-8core=0.022", "--job", "build"])
        out = buf.getvalue()
        self.assertIn("| standard | 2 | 2 | 44m40s | 0m20s | pending | 90 | $0.00 |", out)
        self.assertIn("| tuna-8core | 1 | 1 | 20m00s | 1m00s | pending | 20 | $0.44 |", out)

    def test_paginated_output(self):
        raw = json.dumps({"jobs": STD[0]["jobs"]}) + json.dumps(STD[1])
        merged = rt.parse_pages(raw)
        self.assertEqual(len(merged["jobs"]), 3)
        self.assertEqual(len(rt.job_stats(merged)), 3)

    def test_header_matches_measurement_doc(self):
        doc = (_p.parent.parent / "docs" / "measurement.md").read_text()
        header = rt.render({}, {}).splitlines()[0]
        cols = [c.strip() for c in header.strip("|").split("|")]
        self.assertEqual(len(cols), 8)
        self.assertIn("| arm | runs | jobs | median wall | median queue-to-assign | disk headroom", doc)


if __name__ == "__main__":
    unittest.main()
