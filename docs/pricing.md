# Runner capacity pricing (summary, 2026-12-17)

Full report with all sources:
[pricing-full-2026-12-17.md](pricing-full-2026-12-17.md)
(key numbers below). Prices checked
2026-12-17; Hetzner and OVH both raised prices during 2026, so
older figures online are stale. Re-check before ordering.

## Framing

Matching the hosted pool (60 jobs × 4 vCPU = 240 vCPU) is the
wrong target: the pool saturates at 60 jobs in bursts (60/60,
2026-12-17), but average demand is ~117 runner-hours/day and the
pain is per-job speed/cache/disk, not nominal vCPU count. Fewer, bigger boxes with
warm cache, fast NVMe, and KVM beat the pool on wall-clock for
heavy trusted work.

## Options

| Option | Spec | Cost |
|---|---|---|
| Owned karnataka + bihar | 32c/128 GB + 24t/64 GB | ~power only |
| OVH RISE-L | Ryzen 9 9950X 32t, 128 GB, 2×960 GB NVMe | €199.99/mo (stock spotty) |
| Hetzner AX102 | Ryzen 9 7950X3D 32t, 128 GB, 2×1.92 TB NVMe | €259/mo + €129 setup |
| Hetzner AX162 | EPYC 9454P 96t, 128 GB | €614/mo + €304 setup |
| Hetzner Cloud CCX53 | 32 dedicated vCPU, 128 GB | €453/mo (Helsinki) |
| AWS c7i.8xlarge | 32 vCPU/64 GiB, us-east-1 | $1,042/mo on-demand, ~$690 RI, ~$460 spot, + $80/TB gp3 + $0.09/GB egress |

AWS caveats: no nested KVM except metal (~$7,193/mo); Graviton is
arm64 and doesn't serve x86_64 image/package work; spot
interruption >20% for c7i in us-east-1 makes it unsuitable for
long image builds; egress on image pushes can exceed compute.

## AWS credits

Application pending (James, reply expected within a couple weeks
of 2026-12-17). Burn rate: one 24/7 on-demand c7i.8xlarge + 1 TB
gp3 ≈ $1,120/mo before egress → $1k ≈ 0.9 mo, $5k ≈ 4.5 mo,
$10k ≈ 9 mo. Spot or 12 h/day autoscaling roughly doubles each.
Spend credits on burst overflow and experiments with egress
budgeted — not as the permanent fleet or a savings-plan anchor.

## Recommendation

Owned hardware first (see [runner-plan.md](runner-plan.md)). If
buying: OVH RISE-L or Hetzner AX102, second box only if measured
queue wait stays high after phase 1.
