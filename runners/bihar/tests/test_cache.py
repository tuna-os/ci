"""Validation for the bihar zot mirror/staging manifests (ci#14).

Run: python3 -m unittest discover -s runners/bihar/tests
Needs PyYAML. No cluster required; CI/kubectl --dry-run is the next gate.
"""
import json, os, re, subprocess, unittest
import yaml

D = os.path.join(os.path.dirname(__file__), "..")
def p(*a): return os.path.join(D, *a)
def docs(path):
    with open(path) as f:
        return [d for d in yaml.safe_load_all(f) if d]

class Cache(unittest.TestCase):
    def test_manifests_wellformed(self):
        for f in ("cache/zot.yaml", "cache/warm.yaml", "cache/sync.yaml", "k3s-registries.yaml"):
            for d in docs(p(f)):
                if f.startswith("cache/") and d["kind"] != "Namespace":
                    self.assertIn("kind", d, f)
                    want = "tuna-ci-bihar" if f == "cache/sync.yaml" else "tuna-ci-cache"
                    self.assertEqual(d["metadata"]["namespace"], want, f)

    def zot_cfg(self, name):
        cm = next(d for d in docs(p("cache/zot.yaml"))
                  if d["kind"] == "ConfigMap" and d["metadata"]["name"] == name)
        return json.loads(cm["data"]["config.json"])

    def test_mirror_ondemand_three_upstreams(self):
        regs = self.zot_cfg("zot-mirror-config")["extensions"]["sync"]["registries"]
        got = {r["content"][0]["destination"]: r for r in regs}
        self.assertEqual(set(got), {"/ghcr.io", "/quay.io", "/docker.io"})
        for r in regs:
            self.assertTrue(r["onDemand"])
            self.assertFalse(r.get("pollInterval"))

    def test_staging_requires_auth_and_tls(self):
        c = self.zot_cfg("zot-staging-config")
        self.assertIn("htpasswd", c["http"]["auth"])
        self.assertIn("tls", c["http"])
        self.assertNotIn("sync", c.get("extensions", {}))  # never pulls/publishes itself
        ac = c["http"]["accessControl"]
        self.assertNotIn("anonymousPolicy", json.dumps(ac))

    def test_staging_build_can_push(self):
        ac = self.zot_cfg("zot-staging-config")["http"]["accessControl"]
        pol = ac["repositories"]["staging/**"]["policies"]
        build = next(r for r in pol if "build" in r["users"])
        # HEAD/GET checks + tag overwrite (cosign .sig tags) need read+update
        self.assertTrue({"read", "create", "update"} <= set(build["actions"]))
        self.assertNotIn("delete", build["actions"])

    def test_sync_pod_can_write_records(self):
        cj = next(d for d in docs(p("cache/sync.yaml")) if d["kind"] == "CronJob")
        spec = cj["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        sc = spec.get("securityContext", {})
        self.assertEqual(sc.get("runAsUser"), 1001)  # runner uid, see Containerfile
        self.assertEqual(sc.get("fsGroup"), 1001)

    def test_mirror_is_read_only_for_anonymous(self):
        ac = self.zot_cfg("zot-mirror-config")["http"]["accessControl"]
        self.assertEqual(ac.get("adminPolicy", {}).get("users", []), [])
        for repo, pol in ac["repositories"].items():
            self.assertEqual(pol["anonymousPolicy"], ["read"], repo)
            self.assertEqual(pol.get("defaultPolicy", []), [], repo)
            for rule in pol.get("policies", []):
                self.assertFalse({"create", "update", "delete"} & set(rule["actions"]), repo)
        self.assertIn("**", ac["repositories"])

    def test_staging_has_networkpolicy(self):
        self.assertTrue(any(d["kind"] == "NetworkPolicy" for d in docs(p("cache/zot.yaml"))))

    def test_registries_yaml_mirrors(self):
        m = docs(p("k3s-registries.yaml"))[0]["mirrors"]
        for h in ("ghcr.io", "quay.io", "docker.io"):
            self.assertIn(h, m)
            self.assertTrue(m[h]["endpoint"][0].startswith("http"))
            self.assertEqual(m[h]["rewrite"]["^(.*)"], f"{h}/$1")

    def test_podman_mirror_keeps_upstream(self):
        t = open(p("registries.conf.d/mirror.conf")).read()
        for h in ("ghcr.io", "quay.io", "docker.io"):
            self.assertRegex(t, rf'prefix = "{re.escape(h)}"\nlocation = "{re.escape(h)}"')
        self.assertEqual(t.count("[[registry.mirror]]"), 3)
        self.assertNotIn("blocked", t)
        self.assertIn("registries.conf.d/mirror.conf", open(p("Containerfile")).read())

    def test_containerfile_downloads_retry_and_no_pipes(self):
        t = open(p("Containerfile")).read()
        self.assertNotRegex(t, r"curl[^\n]*\|\s*tar")
        for line in t.splitlines():
            if "curl -" in line and "github.com" in line:
                self.assertIn("--retry 5 --retry-all-errors", line)
        self.assertIn("dl()", t)
        self.assertIn("--connect-timeout 30", t)

    def test_warm_bases_pinned_by_digest(self):
        cm = next(d for d in docs(p("cache/warm.yaml")) if d["kind"] == "ConfigMap")
        lines = [l for l in cm["data"]["pinned-bases.txt"].splitlines() if l and not l.startswith("#")]
        self.assertTrue(lines)
        for l in lines:
            self.assertRegex(l, r"@sha256:[0-9a-f]{64}$")
        self.assertTrue(any(d["kind"] == "CronJob" for d in docs(p("cache/warm.yaml"))))

    def test_sync_by_digest_and_alerts(self):
        s = open(p("cache/sync-staging.sh")).read()
        self.assertIn("@$digest", s)
        self.assertIn("cosign verify", s)
        self.assertIn("ALERT_WEBHOOK", s)
        self.assertNotRegex(s, r"copy[^\n]*:latest")
        r = subprocess.run(["bash", "-n", p("cache/sync-staging.sh")])
        self.assertEqual(r.returncode, 0)
        cj = next(d for d in docs(p("cache/sync.yaml")) if d["kind"] == "CronJob")
        self.assertEqual(cj["spec"]["concurrencyPolicy"], "Forbid")

    def test_staging_cosign_trusts_ca_and_sig_tags_copied(self):
        s = open(p("cache/sync-staging.sh")).read()
        self.assertIn("SSL_CERT_FILE=$STAGING_BUNDLE cosign login", s)
        self.assertRegex(s, r"SSL_CERT_FILE=\$STAGING_BUNDLE cosign verify[^\n]*\n\s*\"\$src\"")
        self.assertNotRegex(s, r"(?<!BUNDLE )cosign verify[^\n]*\n\s*\"\$src\"")
        self.assertIn("sha256-${digest#sha256:}.$suf", s)

    def test_configmap_script_matches_file(self):
        cm = next(d for d in docs(p("cache/sync.yaml")) if d["kind"] == "ConfigMap")
        self.assertEqual(cm["data"]["sync-staging.sh"], open(p("cache/sync-staging.sh")).read())

    def test_staging_readiness_is_unauthenticated(self):
        dep = next(d for d in docs(p("cache/zot.yaml"))
                   if d["kind"] == "Deployment" and d["metadata"]["name"] == "zot-staging")
        probe = dep["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]["httpGet"]
        self.assertEqual(probe["path"], "/readyz")

    def test_mirror_gc_keeps_untagged_digest_pulls(self):
        pol = self.zot_cfg("zot-mirror-config")["storage"]["retention"]["policies"][0]
        self.assertFalse(pol["deleteUntagged"])

    def test_sync_inspect_uses_cert_dir_and_records_share_namespace(self):
        s = open(p("cache/sync-staging.sh")).read()
        self.assertNotRegex(s, r"skopeo inspect[^\n]*--src-cert-dir")
        self.assertRegex(s, r"skopeo inspect[^\n]*--cert-dir")
        ds = docs(p("cache/sync.yaml"))
        cj = next(d for d in ds if d["kind"] == "CronJob")
        vols = cj["spec"]["jobTemplate"]["spec"]["template"]["spec"]["volumes"]
        ca = next(v for v in vols if v["name"] == "ca")["secret"]
        self.assertEqual(ca["items"][0]["key"], "ca.crt")
        self.assertEqual({d["metadata"]["namespace"] for d in ds}, {"tuna-ci-bihar"})

    def test_malformed_record_does_not_abort(self):
        import tempfile, stat
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(d + "/rec/pending"); os.makedirs(d + "/bin"); os.makedirs(d + "/ca")
            open(d + "/rec/pending/bad.json", "w").write("{not json")
            open(d + "/ca/ca.crt", "w").write("x")
            for n in ("cosign",):
                open(d + "/bin/" + n, "w").write("#!/bin/sh\nexit 0\n")
                os.chmod(d + "/bin/" + n, 0o755)
            s = open(p("cache/sync-staging.sh")).read().replace("/etc/staging-ca", d + "/ca")
            open(d + "/s.sh", "w").write(s)
            env = dict(os.environ, PATH=d + "/bin:" + os.environ["PATH"], STAGING_HOST="h",
                       RECORDS_DIR=d + "/rec", STAGING_USER="u", STAGING_PASS="p", GHCR_USER="u",
                       GHCR_TOKEN="t", DOCKER_CONFIG=d + "/dc", STAGING_BUNDLE=d + "/b.crt")
            r = subprocess.run(["bash", d + "/s.sh"], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("malformed record", r.stderr)
            self.assertIn("(recorded_at)", r.stderr)  # stale-age loop also reached

if __name__ == "__main__":
    unittest.main()
