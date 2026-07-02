# Team ubuntu — cost & cost-lifecycle report (dev account 383585068161)

**As of 2026-06-27 · source: AWS Cost Explorer (`aws ce get-cost-and-usage`, UnblendedCost) + live resource inventory · region us-east-1**

The honest version: a small real dev bill, what's attributable to team ubuntu,
and the architectural choices that dominate it. The endpoint→NAT64 cutover landed
~Jun 19 and Cost Explorer has now posted the settled steady-state (CE lags 1–2
days, so only the last day or two are still firming up). Two things changed the
picture since the last refresh: interface-endpoint spend has now **fully stopped**
(only the free S3 gateway remains), and with the endpoint hours gone, a second
standing cost became visible on the same CE "VPC" service line — the **public
IPv4 address charge** (~$1.8/day, ~$54/mo), which was always there but masked by
the larger endpoint total. That correction is the main update below.

---

## 1. `team=ubuntu` spend, June MTD (Jun 1–27), by component
| `component` | June MTD | What it is |
|---|---:|---|
| `platform-tools` | **$130.22** | cluster infra (EKS control plane, VPC/endpoints, NAT) — shared baseline |
| `proshop` | $34.49 | mostly DocumentDB |
| `karpenter` | $7.31 | Karpenter-launched spot nodes + their EBS |
| `versus` / `weather` / `kafka` / `status-app` / `serverless-memo` | <$0.65 each | app workloads, near-zero |
| *(untagged within team=ubuntu)* | $8.26 | small attribution gap — see Housekeeping |

**Where the money is:** the dominant tagged line is **cluster infrastructure
(`platform-tools`, $130)** — driven almost entirely by the VPC egress design (§2).
**Compute is tiny** — the `karpenter` component is $7.31 and team EC2-Compute is
flat — because of the controls in §3. So the cost story is about *infrastructure
shape*, not workload compute. **Caveat:** the public-IPv4 charge on the ALBs + NAT
(~$54/mo, §2) is economically platform-tools but bills **untagged**, so the $130
understates true infra cost by roughly that much.

## 2. The cost story: two infra levers, not one

### 2a. Interface endpoints → NAT64 (shipped, ~90% cut)
A no-NAT IPv6 cluster reaches IPv4-only AWS APIs one of two ways. We ended the
interface-endpoint approach **on 2026-06-19** and moved to NAT64 (the final `elb`
endpoint followed on 2026-06-22).

**The economics (list price, us-east-1).**
| | Interface VPC endpoint | NAT gateway |
|---|---|---|
| Hourly | $0.01 / ENI-hr → **~$7.30/mo per service per AZ** | $0.045/hr → **~$32.85/mo** (flat) |
| Data | $0.01/GB | $0.045/GB |
| Scope | **one service** per endpoint | **all** IPv4-only APIs + IPv4 internet, one gateway |
| At 3 AZ | a service = 3 ENIs = ~$22/mo | still one gateway |

Crossover: one NAT gateway (~$33/mo) costs about **4.5 endpoint-ENIs**. Past
~1.5 services across 3 AZs, NAT wins — and a no-NAT cluster needs *many* services
(ec2, ecr.api/dkr, sts, ssm, eks, sqs, elb, secretsmanager, route53…). So at our
scale NAT64 is far cheaper *and* covers `public.ecr.aws`/github too.

**Our real before/after (Cost Explorer, Jun 1–27 MTD).**
| Usage line | MTD actual | Monthly run-rate |
|---|---:|---:|
| `VpcEndpoint-Hours` (the endpoint set) | **$63.21** (6,321 ENI-hrs) | ~$405/mo *at the Jun-15 peak*; now **frozen — all interface endpoints removed, $0 going forward** |
| `NatGateway-Hours` (1 gateway) | $16.97 (377 hrs) | **~$33/mo** |
| `NatGateway-Bytes` | $0.50 (11 GB) | ~$1.4/mo at current volume |
| `VpcEndpoint-Bytes` | $0.01 | — |

**Bottom line:** endpoints peaked at **~$405/mo run-rate** → NAT64 is **~$33/mo**
— a **~$370/mo (~90%) structural cut**, already shipped, not just recommended.
(Trade-off worth naming: NAT64 needs the one NAT gateway's public IPv4 for the
IPv4-only API path — a deliberate reach-vs-isolation call that also happens to be
much cheaper.)

### 2b. Public IPv4 addresses — the standing cost the teardown revealed
AWS charges **$0.005/hr for every in-use public IPv4 address** (since Feb 2024).
This was always accruing, but on the same CE service (`Amazon Virtual Private
Cloud`) as the much larger endpoint hours, so it was invisible until the endpoints
were removed. Now it's the floor of that line.

| Usage line | MTD actual | Run-rate |
|---|---:|---:|
| `USE1-PublicIPv4:InUseAddress` | **$46.40** (8,070 addr-hrs ≈ ~12 addresses avg) | ~$50/mo |
| `USE2-PublicIPv4:InUseAddress` | $2.33 (406 addr-hrs) | ~$3.6/mo — **a us-east-2 orphan, see Housekeeping** |
| `USE1-PublicIPv4:IdleAddress` | $0.01 | — |

**What holds the addresses (us-east-1 live inventory, 10 ENIs):** the 3 internet-
facing ALBs (ingress-nginx / argocd / kafka-ui) = 3 × 3 AZ = **9 public ENIs**, plus
the **1 NAT gateway** IP. The NAT IP is structural (NAT64 needs it). The 9 ALB IPs
are the lever: each internet-facing ALB across 3 AZs is ~$11/mo in IPv4 charges
alone — consolidating to one shared ingress ALB, or making any of the three
internal, would cut this directly.

**The cutover, day by day** (`Amazon Virtual Private Cloud` service, $/day):
`Jun13 $13.03 · Jun14 $13.37 · Jun15 $13.56 (peak) · Jun16 $8.98 · Jun17 $7.78 · Jun18 $7.81 · Jun19 $6.69 · Jun20 $2.04 · Jun21 $2.04 · Jun22 $1.95 · Jun23 $1.32 · Jun24 $1.71 · Jun25 $1.80 · Jun26 $1.80 · Jun27 $0.68 ↓(partial)` — the
decline is the endpoints being torn down. **Correction vs the prior refresh:** this
line does **not** clear to ~$0. It settles to a **~$1.7–1.8/day floor** — the public
IPv4 charge above, not endpoint hours (those stopped). The earlier "$0.82 → ~$0"
read was unsettled Jun-24 data that later posted up to $1.71. The standing NAT
gateway (~$33/mo, ~$1.1/day) bills separately under `EC2 - Other`, so it is *not*
on this line.

## 3. By component

### 3a. `platform-tools` (cluster infrastructure) — $130.22 MTD
The team's biggest line — shared baseline, not a single workload.
| Service | MTD | Note |
|---|---:|---|
| VPC (interface endpoints) | **$63.22** | the endpoint egress design — see §2a; endpoints now removed, so this is the frozen pre-teardown MTD total (~$0 going forward) |
| EKS control plane | $40.47 | fixed $0.10/hr → ~$73/mo run-rate for the one cluster |
| EC2 – Other (NAT + EBS) | $17.54 | NAT gateway hours (~$33/mo, the standing egress cost) + baseline ASG node disks |
| Elastic Load Balancing | $8.86 | the 3 ALBs (ingress-nginx, argocd, kafka-ui) |
| ECR / S3 | $0.13 | registry + S3 gateway traffic |

*Note: the ~$54/mo **public-IPv4 charge** on these same ALBs + the NAT gateway (§2b)
does not appear in this table — those ENI/EIP resources aren't `component`-tagged,
so the charge lands in the account untagged bucket. Economically it belongs here.*

*The cluster runs with **zero interface endpoints** — only the free S3 gateway
remains (`elb` endpoint dropped 2026-06-22, confirmed). The AWS Load Balancer
Controller reaches the ELB API over NAT64 like the other services.*

### 3b. `proshop` — $34.49 MTD
Almost entirely **Amazon DocumentDB ($34.42)** + a little ECR ($0.08). DocumentDB
is an always-on managed cluster, so it's a steady **~$38/mo run-rate** — the
largest *workload* (non-infrastructure) line in team ubuntu. Whether to downsize
or pause it when idle in dev is the proshop owner's call; flagged here for
visibility.

### 3c. `karpenter` (compute) — $7.31 MTD
Karpenter-launched spot nodes + their EBS. The figure is **unchanged since the
2026-06-22 refresh** — no new Karpenter compute fired in the window (consolidation
kept the fleet at zero between bursts; team EC2-Compute is flat). Kept low by
deliberate cost-lifecycle controls in the NodePool / Helm values:
- **Spot-first, on-demand fallback** (`capacity-type: ["spot","on-demand"]`) —
  spot is the default; on-demand only backstops unavailable capacity.
- **Consolidation** (`WhenEmptyOrUnderutilized`, `consolidateAfter: 5m`) — idle
  nodes reclaimed in ~5 min (verified: post-test NodeClaims drained on the timer),
  so spend is bursty-near-zero, not a standing fleet.
- **NodePool ceiling** (`limits: cpu 20 / memory 80Gi`) — guardrail against a bad
  deploy scaling into unbounded spend.
- **Right-sized family** (`t3.medium` + `t3a.medium`) — no oversizing; AMD `t3a`
  adds a cheaper spot pool.
- **Live pricing** (`isolatedVPC: false`, once NAT64 made the pricing API
  reachable) — bin-packs on real spot/on-demand prices.
- **ECR pull-through over the free S3 gateway** — image layers avoid NAT
  data-processing charges.

*Housekeeping (account-level, flagged):*
- **Public IPv4 cleanup (new).** A stray public-IPv4 ENI in **us-east-2**
  (`13.59.181.30`, no description, outside the project's us-east-1 footprint) bills
  ~$3.6/mo for nothing — safe to release. The us-east-1 ALB IPv4 charges (~$50/mo,
  §2b) are the bigger lever: review whether all 3 ALBs must be internet-facing.
- **EBS:** the account carries many small **gp2** volumes (1–10 GB) from other
  workloads; the cluster's nodes use **gp3 20 GB**.
- **Untagged spend:** **$314.62** of the account total (Jun 1–27, ~59% of $532.82)
  is `component`-untagged. The shape explains most of it: cost-allocation tags are
  **payer-side and not retroactive**, and **tagging only activated ~Jun 9** (zero
  tagged spend Jun 1–8). So **~$143 booked Jun 1–8 is pre-activation and
  permanently unattributable**; of the rest, the public-IPv4 charge (~$49 MTD, §2b)
  is untagged-but-explained, and the residual is a shrinking partial-tag gap.

---
*Reproduce:*
- By component: `AWS_PROFILE=ubuntu-dev aws ce get-cost-and-usage --time-period Start=2026-06-01,End=2026-06-28 --granularity MONTHLY --metrics UnblendedCost --filter '{"Tags":{"Key":"team","Values":["ubuntu"]}}' --group-by Type=TAG,Key=component`
- Endpoint vs NAT usage lines: `... --granularity MONTHLY --metrics UnblendedCost UsageQuantity --group-by Type=DIMENSION,Key=USAGE_TYPE` then grep `VpcEndpoint|NatGateway` (note: `NatGateway-Hours` rolls up under the `EC2 - Other` service, `VpcEndpoint-Hours` under `Amazon Virtual Private Cloud`)
- **Public IPv4 charge:** same usage-type query, grep `PublicIPv4` — `InUseAddress` is the $0.005/hr charge on attached public IPv4 (ALB ENIs + NAT). This also lands on the `Amazon Virtual Private Cloud` CE service line, so that line ≠ interface endpoints alone.
- **Daily VPC trend:** `... --granularity DAILY --time-period Start=2026-06-15,End=<today+1> --metrics UnblendedCost --filter '{"Dimensions":{"Key":"SERVICE","Values":["Amazon Virtual Private Cloud"]}}'` — add `--group-by Type=DIMENSION,Key=USAGE_TYPE` to separate endpoint hours from the PublicIPv4 floor.
- Public-IPv4 inventory: `aws ec2 describe-network-interfaces --query 'NetworkInterfaces[?Association.PublicIp!=\`null\`].[InterfaceType,Description]'` (repeat with `--region us-east-2` to catch the orphan).
- Endpoints inventory: `aws ec2 describe-vpc-endpoints --query 'VpcEndpoints[].[ServiceName,VpcEndpointType,length(SubnetIds)]'` — now returns only the `s3` Gateway endpoint (zero interface endpoints).
