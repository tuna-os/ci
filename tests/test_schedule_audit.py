import importlib.util, pathlib, unittest

_p = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "schedule-audit.py"
_s = importlib.util.spec_from_file_location("schedule_audit", _p)
sa = importlib.util.module_from_spec(_s)
_s.loader.exec_module(sa)

HOURLY = """\
name: hourly
on:
  schedule:
    - cron: '0 * * * *'
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - run: echo
"""

DAILY = """\
name: daily
on:
  schedule:
    - cron: "0 3 * * *"   # nightly
  workflow_dispatch:
jobs: {}
"""

RUN_ID = """\
name: x
on:
  schedule:
    - cron: '30 4 * * *'
concurrency:
  group: ${{ github.workflow }}-${{ github.run_id }}
  cancel-in-progress: true
jobs: {}
"""

PROPER = """\
name: x
on:
  schedule:
    - cron: '0 */6 * * *'
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: false
jobs: {}
"""

GATE = """\
name: x
on:
  schedule:
    - cron: '0 9 * * *'
jobs:
  gate:
    runs-on: ubuntu-latest
    steps:
      - run: |
          gh run list --workflow ci.yml --commit "$GITHUB_SHA" --status success
"""

REUSABLE_GATE = """\
name: x
on:
  schedule:
    - cron: '0 9 * * *'
jobs:
  gate:
    permissions:
      actions: read
    uses: tuna-os/ci/.github/workflows/reusable-schedule-gate.yml@main
  real-work:
    needs: gate
    if: needs.gate.outputs.skip != 'true'
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
"""

DUAL = """\
name: x
on:
  push:
    branches: [main]
  pull_request:
  schedule:
    - cron: '0 2 * * 1-5'
jobs: {}
"""

PLAIN = """\
name: p
on: [push]
jobs: {}
"""


class ScheduleAudit(unittest.TestCase):
    def test_hourly(self):
        r = sa.audit(HOURLY)
        self.assertTrue(r["scheduled"])
        self.assertTrue(r["crons"][0]["hourly"])
        self.assertEqual(len(r["crons"][0]["hours"]), 24)
        self.assertFalse(r["working_concurrency"])
        self.assertFalse(r["push"])

    def test_daily_0300(self):
        r = sa.audit(DAILY)
        self.assertEqual(r["crons"][0]["hours"], [3])
        self.assertFalse(r["crons"][0]["hourly"])

    def test_run_id_group_flagged(self):
        r = sa.audit(RUN_ID)
        self.assertTrue(r["run_id_group"])
        self.assertFalse(r["working_concurrency"])

    def test_proper_group(self):
        r = sa.audit(PROPER)
        self.assertFalse(r["run_id_group"])
        self.assertTrue(r["working_concurrency"])
        self.assertEqual(r["crons"][0]["hours"], [0, 6, 12, 18])

    def test_sha_gate(self):
        self.assertTrue(sa.audit(GATE)["sha_gate"])
        self.assertFalse(sa.audit(HOURLY)["sha_gate"])
        self.assertTrue(sa.has_sha_gate(
            "gh api repos/o/r/actions/runs?head_sha=$GITHUB_SHA&status=success"))

    def test_reusable_gate(self):
        self.assertTrue(sa.audit(REUSABLE_GATE)["sha_gate"])
        self.assertTrue(sa.has_sha_gate(
            "jobs:\n  g:\n    uses: ./.github/workflows/reusable-schedule-gate.yml"))
        self.assertFalse(sa.has_sha_gate("jobs:\n  g:\n    uses: o/r/.github/workflows/other.yml@main"))

    def test_dual_triggers(self):
        r = sa.audit(DUAL)
        self.assertTrue(r["scheduled"] and r["push"] and r["pull_request"])

    def test_not_scheduled(self):
        r = sa.audit(PLAIN)
        self.assertFalse(r["scheduled"])
        self.assertTrue(r["push"])

    def test_summary(self):
        s = sa.summarize([sa.audit(t) for t in (HOURLY, DAILY, RUN_ID, PROPER, GATE, DUAL)])
        self.assertEqual(s["crons"], 6)
        self.assertEqual(s["hourly"], 1)
        # hourly, 03:00, 04:30, 02:00 weekdays => 4 in 02-08; PROPER has hour 6 too
        self.assertEqual(s["fire_02_08"], 5)
        self.assertEqual(s["workflows_without_working_concurrency"], 5)
        self.assertEqual(s["hist"][3], 2)  # hourly + daily


if __name__ == "__main__":
    unittest.main()
