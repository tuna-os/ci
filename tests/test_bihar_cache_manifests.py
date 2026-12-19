"""Offline checks for runners/bihar/cache manifests (ci#13). No cluster."""
import pathlib, re, unittest

try:
    import yaml
except ImportError:  # PyYAML is not stdlib; see tests/requirements.txt
    raise unittest.SkipTest("PyYAML missing: pip install -r tests/requirements.txt")

ROOT = pathlib.Path(__file__).resolve().parent.parent / "runners" / "bihar"
CACHE = ROOT / "cache"
UNITS = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40}
LIMIT = 1.2e12


def load(p):
    return [d for d in yaml.safe_load_all(p.read_text()) if d]


def size(s):
    m = re.fullmatch(r"(\d+)(Ki|Mi|Gi|Ti)", s)
    return int(m[1]) * UNITS[m[2]]


def pvcs():
    return [d for f in (CACHE / "tool-cache-pvcs.yaml", ROOT / "graphroot-pvcs.yaml")
            for d in load(f) if d["kind"] == "PersistentVolumeClaim"]


def slot_files():
    return {n: load(CACHE / f"values-slot-{n}.yaml")[0] for n in range(1, 5)}


def mounts_and_volumes(values):
    spec = values["template"]["spec"]
    for c in spec["containers"]:
        for m in c["volumeMounts"]:
            yield c, m
    

def cronjob_specs():
    for f in ("prune-cronjob.yaml", "disk-alert-cronjob.yaml"):
        for d in load(CACHE / f):
            if d["kind"] == "CronJob":
                yield d


class T(unittest.TestCase):
    def test_pvc_names_slot_suffixed(self):
        names = [p["metadata"]["name"] for p in pvcs()]
        self.assertEqual(len(names), len(set(names)))
        for n in names:
            self.assertRegex(n, r"^tuna-ci-(toolcache|graphroot)-[1-4]$")
        self.assertEqual(len([n for n in names if "toolcache" in n]), 4)

    def test_total_storage_within_budget(self):
        total = sum(size(p["spec"]["resources"]["requests"]["storage"]) for p in pvcs())
        self.assertLessEqual(total, LIMIT)

    def test_no_claim_shared_between_slots(self):
        seen = {}
        for n, v in slot_files().items():
            self.assertEqual(v["runnerScaleSetName"], f"tuna-ci-bihar-{n}")
            self.assertEqual(v["maxRunners"], 1)
            self.assertEqual(v["scaleSetLabels"], ["tuna-ci-bihar"])
            for vol in v["template"]["spec"]["volumes"]:
                claim = vol.get("persistentVolumeClaim", {}).get("claimName")
                if claim:
                    self.assertTrue(claim.endswith(f"-{n}"), claim)
                    self.assertNotIn(claim, seen)
                    seen[claim] = n
        self.assertEqual(len(seen), 8)

    def test_slots_differ_only_in_slot_number(self):
        texts = {n: (CACHE / f"values-slot-{n}.yaml").read_text() for n in range(1, 5)}
        norm = {n: re.sub(rf"(bihar|toolcache|graphroot)-{n}\b", r"\1-N", t)
                for n, t in texts.items()}
        norm = {n: re.sub(rf"slot {n}\b", "slot N", t) for n, t in norm.items()}
        self.assertEqual(len(set(norm.values())), 1)

    def test_no_var_mounts_or_credentials(self):
        for v in list(slot_files().values()) + [load(CACHE / "values-slot-template.yaml")[0]]:
            for _, m in mounts_and_volumes(v):
                p = m["mountPath"]
                self.assertNotIn(p, ("/var", "/var/cache"))
                if p.startswith("/var/lib/containers"):
                    self.assertEqual(p, "/var/lib/containers")
                self.assertFalse(p.startswith("/home/runner/work") and
                                 m["name"] != "work")
        for c in cronjob_specs():
            for ct in c["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]:
                for m in ct["volumeMounts"]:
                    self.assertNotIn(m["mountPath"], ("/var", "/var/cache"))

    def test_work_is_not_a_pvc(self):
        for v in slot_files().values():
            for vol in v["template"]["spec"]["volumes"]:
                if vol["name"] == "work":
                    self.assertIn("ephemeral", vol)

    def test_cache_env_under_cache(self):
        for v in slot_files().values():
            env = {e["name"]: e["value"] for e in v["template"]["spec"]["containers"][0]["env"]}
            for k in ("GRADLE_USER_HOME", "CARGO_HOME", "SCCACHE_DIR", "XDG_CACHE_HOME"):
                self.assertTrue(env[k].startswith("/cache/"), k)
            self.assertEqual(env["CI_DNF_CACHEDIR"], "/cache/dnf")
            for k, val in env.items():
                if k.startswith("CI_") and k.endswith("CACHEDIR"):
                    self.assertTrue(val.startswith("/cache/"), k)
            mounts = {m["name"]: m["mountPath"] for _, m in mounts_and_volumes(v)}
            self.assertEqual(mounts["toolcache"], "/cache")
            self.assertEqual(mounts["containers-root"], "/var/lib/containers")

    def test_cronjobs_hardened(self):
        jobs = list(cronjob_specs())
        self.assertEqual(len(jobs), 9)
        for j in jobs:
            self.assertIs(j["spec"]["jobTemplate"]["spec"]["template"]["spec"]
                          ["automountServiceAccountToken"], False)

    def test_prune_pods_split_and_isolated(self):
        for j in cronjob_specs():
            n = j["metadata"]["name"]
            if not n.startswith("tuna-ci-cache-prune-"):
                continue
            spec = j["spec"]["jobTemplate"]["spec"]["template"]["spec"]
            claims = [v["persistentVolumeClaim"]["claimName"] for v in spec["volumes"]
                      if "persistentVolumeClaim" in v]
            self.assertEqual(len(claims), 1, n)
            if "graphroot" in n:
                self.assertIs(spec.get("hostUsers"), False, n)
                self.assertNotIn("fsGroup", spec.get("securityContext", {}), n)
            else:
                self.assertTrue(claims[0].startswith("tuna-ci-toolcache-"), n)

    def test_graphroot_prune_is_safe(self):
        text = (CACHE / "prune-cronjob.yaml").read_text()
        self.assertNotIn("buildah rm", text)
        self.assertNotIn("|| echo 0", text)

    def test_prune_jobs_use_own_slot_claims(self):
        for j in cronjob_specs():
            n = j["metadata"]["name"]
            if not n.startswith("tuna-ci-cache-prune-"):
                continue
            slot = n.rsplit("-", 1)[1]
            for vol in j["spec"]["jobTemplate"]["spec"]["template"]["spec"]["volumes"]:
                c = vol.get("persistentVolumeClaim", {}).get("claimName")
                if c:
                    self.assertTrue(c.endswith(f"-{slot}"), (n, c))

    def test_alert_thresholds_and_no_scaling(self):
        text = (CACHE / "disk-alert-cronjob.yaml").read_text()
        for s in ("-ge 90", "-ge 80", "-ge 70", "FAIL", "maxRunners=0"):
            self.assertIn(s, text)
        self.assertNotRegex(text, r"kubectl\s+(scale|patch)|helm upgrade tuna.*&&")


if __name__ == "__main__":
    unittest.main()
