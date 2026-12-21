import copy, importlib.util, json, pathlib, unittest
from unittest import mock

_root = pathlib.Path(__file__).resolve().parent.parent
_s = importlib.util.spec_from_file_location("overflow_router", _root / "scripts" / "overflow-router.py")
r = importlib.util.module_from_spec(_s)
_s.loader.exec_module(r)

CFG = json.loads((_root / "data" / "overflow-router.json").read_text())
NOW = r.ts("2026-12-21T21:30:00Z")
TICK = 180


def iso(t):
    return r.dt.datetime.fromtimestamp(t, r.dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def job(waited, status="completed", label="ubuntu-latest", ago=60, repo="a", **kw):
    """A job that waited `waited` s and started `ago` s ago, or is queued."""
    kw["run_url"] = f"https://api.github.com/repos/o/{repo}/actions/runs/1"
    if status == "queued":
        return {"status": status, "labels": [label], "created_at": iso(NOW - waited),
                "started_at": iso(NOW - waited), **kw}
    return {"status": status, "labels": [label], "created_at": iso(NOW - ago - waited),
            "started_at": iso(NOW - ago), **kw}


def pod(cpu, memory, phase="Running"):
    return {"spec": {"containers": [{"resources": {"requests": {"cpu": cpu, "memory": memory}}}]},
            "status": {"phase": phase}}


def runner(phase="Running", age=60):
    return {"metadata": {"creationTimestamp": iso(NOW - age)}, "status": {"phase": phase}}


def cluster(**over):
    ok = [{"type": "Ready", "status": "True"}] + [
        {"type": t, "status": "False"} for t in ("DiskPressure", "MemoryPressure", "PIDPressure")]
    c = {
        "node": {"spec": {}, "status": {"conditions": ok, "allocatable": {"cpu": "24", "memory": "64000000Ki"}}},
        "lease": {"spec": {"renewTime": iso(NOW - 5)}},
        "stats": {"node": {"cpu": {"time": iso(NOW - 5), "usageNanoCores": 2e9},
                           "io": {"psi": {"some": {"avg60": 3.7}}}}},
        "pods": [pod("500m", "1Gi")],
        "listeners": [{"status": {"conditions": [
            {"type": "Ready", "status": "True", "lastTransitionTime": iso(NOW - 3600)}]}}],
        "scale_set": {"spec": {"maxRunners": 4, "template": {"spec": pod("2", "8Gi")["spec"]}}},
        "runners": [],
        "refused": None,
    }
    c.update(over)
    return c


def m(hosted=300, cluster=30, **kw):
    return {"error": None, "problem": None, "hosted": hosted, "cluster": cluster, **kw}


def ticks(measurements, state=None, step=TICK, start=NOW):
    """Modes after each measurement, one tick apart."""
    state, modes = state or {}, []
    for i, x in enumerate(measurements):
        state = r.decide(state, x, CFG, start + i * step)
        modes.append(state["mode"])
    return modes, state


class HostedWait(unittest.TestCase):
    def wait(self, *per_repo):
        jobs = [{**j, "run_url": f"https://api.github.com/repos/o/r{i}/actions/runs/1"}
                for i, group in enumerate(per_repo) for j in group]
        return r.hosted_wait(jobs, CFG, NOW)

    def test_median_of_repository_medians(self):
        self.assertEqual(self.wait([job(10), job(20), job(30)], [job(200)], [job(300)]), 200)

    def test_one_throttled_matrix_is_not_a_queue(self):
        self.assertEqual(self.wait([job(900)] * 100, [job(5)], [job(7)]), 7)

    def test_queued_jobs_count_with_their_age(self):
        self.assertEqual(self.wait(*[[job(600, "queued")]] * 3), 600)

    def test_ignored_jobs(self):
        noise = [
            job(5, "queued"),                  # only just queued
            job(900, label="macos-15"),        # another pool
            job(900, label="tuna-ci-bihar"),   # our own
            job(900, ago=3600),                # started long ago
            job(900, conclusion="skipped"),
            job(7 * 3600, "queued"),           # zombie
        ]
        self.assertIsNone(self.wait(*[noise] * 5))

    def test_too_few_repositories(self):
        self.assertIsNone(self.wait([job(600)] * 9, [job(600)] * 9))


class Cluster(unittest.TestCase):
    def problem(self, **over):
        return r.cluster_problem(cluster(**over), CFG, NOW)

    def with_condition(self, kind, status):
        c = copy.deepcopy(cluster()["node"])
        for x in c["status"]["conditions"]:
            if x["type"] == kind:
                x["status"] = status
        return c

    def test_healthy(self):
        self.assertIsNone(self.problem())

    def test_unhealthy(self):
        listener = {"status": {"conditions": [
            {"type": "Ready", "status": "True", "lastTransitionTime": iso(NOW - 30)}]}}
        stats = cluster()["stats"]["node"]
        cases = {
            "node not Ready": {"node": self.with_condition("Ready", "Unknown")},
            "DiskPressure": {"node": self.with_condition("DiskPressure", "True")},
            "node cordoned": {"node": {**cluster()["node"], "spec": {"unschedulable": True}}},
            "node lease stale": {"lease": {"spec": {"renewTime": iso(NOW - 600)}}},
            "listener not ready or just restarted": {"listeners": [listener]},
            "node stats stale": {"stats": {"node": {**stats, "cpu": {"time": iso(NOW - 600), "usageNanoCores": 0}}}},
            "node CPU busy": {"stats": {"node": {**stats, "cpu": {"time": iso(NOW), "usageNanoCores": 20e9}}}},
            "node IO pressure": {"stats": {"node": {**stats, "io": {"psi": {"some": {"avg60": 60}}}}}},
            "runner stuck Pending": {"runners": [runner("Pending", 300)]},
            "runner failed to start": {"runners": [runner("Failed")]},
            "runner pods refused: denied": {"refused": "denied"},
        }
        for want, over in cases.items():
            self.assertEqual(self.problem(**over), want)
        self.assertEqual(self.problem(listeners=[]), "listener not ready or just restarted")

    def test_admission_is_a_dry_run_of_the_runner_pod(self):
        with mock.patch.object(r, "run") as run:
            self.assertIsNone(r.admission_refusal(["kubectl"], cluster()["scale_set"]))
        self.assertIn("--dry-run=server", run.call_args.args[0])
        self.assertEqual(json.loads(run.call_args.kwargs["stdin"])["spec"],
                         cluster()["scale_set"]["spec"]["template"]["spec"])
        with mock.patch.object(r, "run", side_effect=r.ProbeError("denied")):
            self.assertEqual(r.admission_refusal(["kubectl"], cluster()["scale_set"]), "denied")

    def wait(self, jobs=(), **over):
        return r.cluster_wait(cluster(**over), jobs, CFG, NOW)

    def test_wait(self):
        self.assertEqual(self.wait(), CFG["start_seconds"])
        self.assertEqual(self.wait(runners=[runner()] * 4), CFG["full_seconds"])
        self.assertEqual(self.wait(runners=[runner("Succeeded")] * 4), CFG["start_seconds"])
        self.assertEqual(self.wait([job(500, "queued", "tuna-ci-bihar")]), 500)

    def test_wait_when_node_has_no_room(self):
        self.assertEqual(self.wait(pods=[pod("23", "1Gi")]), CFG["full_seconds"])
        self.assertEqual(self.wait(pods=[pod("1", "60Gi")]), CFG["full_seconds"])
        self.assertEqual(self.wait(pods=[pod("23", "1Gi", "Succeeded")]), CFG["start_seconds"])


class Decide(unittest.TestCase):
    def test_switches_after_consecutive_ticks(self):
        self.assertEqual(ticks([m(), m(), m()])[0], ["hosted", "cluster", "cluster"])

    def test_one_spike_does_not_switch(self):
        self.assertEqual(set(ticks([m(), m(hosted=20)] * 5)[0]), {"hosted"})

    def test_between_thresholds_keeps_the_side(self):
        middle = [m(hosted=90)] * 5
        self.assertEqual(set(ticks(middle)[0]), {"hosted"})
        self.assertEqual(set(ticks([m(), m()] + middle)[0][1:]), {"cluster"})

    def test_returns_when_hosted_recovers(self):
        self.assertEqual(ticks([m(), m(), m(hosted=20), m(hosted=20)])[0][1:],
                         ["cluster", "cluster", "hosted"])

    def test_returns_when_the_cluster_is_slower(self):
        self.assertEqual(ticks([m(), m(), m(cluster=400), m(cluster=400)])[0][-1], "hosted")

    def test_no_switch_to_an_equally_busy_cluster(self):
        self.assertEqual(set(ticks([m(hosted=150, cluster=120)] * 5)[0]), {"hosted"})

    def test_too_few_samples_means_hosted(self):
        self.assertEqual(ticks([m(), m(), m(hosted=None), m(hosted=None)])[0][-1], "hosted")

    def test_fault_returns_at_once_and_cools_down(self):
        for fault in ({"problem": "node not Ready"}, {"error": "kubectl: TimeoutExpired"}):
            modes, state = ticks([m(), m(), {**m(), **fault}, m(), m(), m()])
            self.assertEqual(modes[1:], ["cluster"] + ["hosted"] * 4)
            after = NOW + 3 * TICK + CFG["cooldown_seconds"]
            self.assertEqual(ticks([m(), m()], state, start=after)[0], ["hosted", "cluster"])

    def test_stale_state_starts_over_as_hosted(self):
        _, state = ticks([m(), m()])
        self.assertEqual(state["mode"], "cluster")
        later = r.decide(state, m(), CFG, state["at"] + CFG["stale_seconds"] + 1)
        self.assertEqual((later["mode"], later["streak"]), ("hosted", 1))


class Variable(unittest.TestCase):
    def test_lease_is_the_utc_hour(self):
        self.assertEqual(r.value_for("cluster", NOW), "2026-12-21T21")
        self.assertEqual(r.value_for("cluster", NOW + 1800), "2026-12-21T22")
        self.assertEqual(r.value_for("hosted", NOW), "hosted")

    def route(self, have, mode, apply=True):
        with mock.patch.object(r, "read_variable", return_value=have), \
                mock.patch.object(r, "write_variable") as write:
            actions, failed = r.route(["o/r"], mode, apply, lambda: NOW)
        self.assertFalse(failed)
        return [c.args for c in write.call_args_list]

    def test_writes_only_changes(self):
        self.assertEqual(self.route("hosted", "cluster"), [("o/r", "2026-12-21T21")])
        self.assertEqual(self.route("2026-12-21T20", "cluster"), [("o/r", "2026-12-21T21")])
        self.assertEqual(self.route("2026-12-21T21", "cluster"), [])
        self.assertEqual(self.route("2026-12-21T21", "hosted"), [("o/r", "hosted")])
        self.assertEqual(self.route(None, "hosted"), [])

    def test_leaves_a_persons_value_alone(self):
        for mode in ("hosted", "cluster"):
            self.assertEqual(self.route("off", mode), [])

    def test_dry_run_writes_nothing(self):
        self.assertEqual(self.route("hosted", "cluster", apply=False), [])

    def test_one_failing_repository_does_not_stop_the_others(self):
        with mock.patch.object(r, "read_variable", side_effect=[r.ProbeError("HTTP 500"), "hosted"]), \
                mock.patch.object(r, "write_variable") as write:
            _, failed = r.route(["o/a", "o/b"], "cluster", True, lambda: NOW)
        self.assertTrue(failed)
        write.assert_called_once_with("o/b", "2026-12-21T21")


class Measure(unittest.TestCase):
    def test_failures_become_errors(self):
        with mock.patch.object(r, "fetch_jobs", return_value=[]):
            with mock.patch.object(r, "fetch_cluster", side_effect=r.ProbeError("kubectl: down")):
                self.assertEqual(r.measure(CFG, NOW), {"error": "kubectl: down"})
            with mock.patch.object(r, "fetch_cluster", return_value={}):
                self.assertIn("unexpected data", r.measure(CFG, NOW)["error"])

    def test_low_api_budget_is_a_failure(self):
        low = {"resources": {"core": {"remaining": 10}}}
        with mock.patch.object(r, "run_json", return_value=low), self.assertRaises(r.ProbeError):
            r.fetch_jobs(CFG)

    def test_job_calls_are_capped_and_shared_between_repositories(self):
        calls = []

        def fake(cmd):
            path = cmd[2]
            if path == "rate_limit":
                return {"resources": {"core": {"remaining": 5000}}}
            if path.endswith("per_page=20"):
                return {"workflow_runs": [{"id": i} for i in range(20)]}
            calls.append(path.split("/runs/")[0])
            return {"jobs": []}
        with mock.patch.object(r, "run_json", side_effect=fake):
            r.fetch_jobs(CFG)
        self.assertEqual(len(calls), CFG["max_job_calls"])
        self.assertEqual(len(set(calls)), len(CFG["probe_repos"]))


if __name__ == "__main__":
    unittest.main()
