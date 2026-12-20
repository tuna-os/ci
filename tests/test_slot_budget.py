import importlib.util, json, pathlib, tempfile, unittest, contextlib, io

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "slot-budget.py"
_s = importlib.util.spec_from_file_location("slot_budget", _p)
sb = importlib.util.module_from_spec(_s)
_s.loader.exec_module(sb)


def j(start, end, repo="a", wf="ci", run=1, **kw):
    return {"repo": repo, "workflow": wf, "run_id": run,
            "started_at": f"2026-12-10T10:{start:02d}:00Z",
            "completed_at": f"2026-12-10T10:{end:02d}:00Z", **kw}


class Sweep(unittest.TestCase):
    def test_overlap(self):
        peak, t, _ = sb.sweep([j(0, 10), j(5, 15), j(20, 30)])
        self.assertEqual(peak, 2)
        self.assertEqual(t.minute, 5)

    def test_touching_not_overlapping(self):
        self.assertEqual(sb.sweep([j(0, 10), j(10, 20)])[0], 1)

    def test_nested(self):
        self.assertEqual(sb.sweep([j(0, 30), j(5, 25), j(10, 20)])[0], 3)

    def test_p95_time_weighted(self):
        # level 1 for 19 min, level 2 for 1 min -> p95 is 1
        self.assertEqual(sb.sweep([j(0, 20), j(19, 20)])[2], 1)
        self.assertEqual(sb.sweep([j(0, 20), j(5, 20)])[2], 2)

    def test_empty(self):
        self.assertEqual(sb.sweep([]), (0, None, 0))


class SelfHosted(unittest.TestCase):
    def test_excluded(self):
        jobs = [j(0, 10), j(0, 10, labels=["self-hosted", "linux"]),
                j(0, 10, runner_group_name="karnataka"),
                j(0, 10, runner_group_name="GitHub Actions", labels=["ubuntu-latest"])]
        self.assertEqual(sb.sweep(jobs)[0], 2)
        self.assertEqual(sb.aggregate(jobs)["org"]["jobs"], 2)
        self.assertEqual(sb.aggregate(jobs)["org"]["hosted_min"], 20.0)


class Aggregate(unittest.TestCase):
    def test_jobs_per_run(self):
        jobs = [j(0, 10, run=1), j(0, 10, run=1), j(0, 10, run=1),
                j(0, 5, run=2), {"repo": "a", "workflow": "ci", "run_id": 3},
                j(0, 10, repo="b", wf="x", run=4)]
        a = sb.aggregate(jobs)
        self.assertEqual(a["repos"]["a"]["runs"], 3)
        self.assertEqual(a["repos"]["a"]["jobs"], 4)
        self.assertEqual(a["repos"]["a"]["jobs_per_run_median"], 1)
        self.assertEqual(a["repos"]["a"]["jobs_per_run_p90"], 3)
        self.assertEqual(a["repos"]["a"]["hosted_min"], 35.0)
        self.assertEqual(a["workflows"]["b/x"]["jobs"], 1)
        self.assertEqual(a["org"]["runs"], 4)

    def test_headroom(self):
        self.assertEqual(sb.headroom(136, 180), (44, 44 / 180 * 100))
        a = sb.aggregate([j(0, 10), j(0, 10)], cap=10)
        self.assertEqual(a["org"]["headroom"], 8)
        self.assertEqual(a["org"]["headroom_pct"], 80.0)
        self.assertEqual(sb.headroom(190, 180)[0], -10)


class Cli(unittest.TestCase):
    def test_offline_json(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write("\n".join(json.dumps(x) for x in [j(0, 10), j(5, 15)]) + "\n")
            f.flush()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = sb.main(["--jobs-file", f.name, "--json", "--cap", "180"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["org"]["peak"], 2)

    def test_markdown(self):
        self.assertIn("| a | 1 | 1 |", sb.render(sb.aggregate([j(0, 10)])))


if __name__ == "__main__":
    unittest.main()
