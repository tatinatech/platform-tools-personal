# Working with AI — `MRP25CUBUN-4` Karpenter & cost-lifecycle (platform-tools)

*Author: Sevgi Aslan-Baysal. Story assigned: June 3, 2026. Story completed: June 22, 2026.*
*Repo: `platform-tools-25c-ubuntu` (Karpenter Helm `values.yaml`, the `ec2nodeclass.yaml` / `nodepool.yaml` manifests, and the `deploy-platform-tools.yaml` GitHub Actions workflow).*
*Cluster: `ubuntu-dev-cluster` (IPv6-primary, no-NAT → NAT64) in account `383585068161`.*

> Scope note: this is the **platform-tools slice** of this story — the
> Kubernetes/Helm/CI side. The terraform-infra slice (IAM + SQS +
> EventBridge + ECR module, the root, the tagging convention, branch-keyed
> state) has its own `WORKING-WITH-AI.md` in that repo; cross-references are
> marked *(see terraform-infra memoir)*.
>
> **Network timeline (matters for the decisions below).** The cluster
> started **no-NAT** (IPv6 + egress-only IGW). **NAT64+DNS64 was added later**
> (for argocd/kafka), which made IPv4-only AWS APIs *and* `public.ecr.aws`
> reachable; then the interface VPC endpoints were dropped so everything
> rides NAT64. Several early decisions below were made for the no-NAT design
> and **relaxed once NAT64 landed** — noted inline where that happened.
>
> **Cost-lifecycle decisions live here** (spot-first capacity, instance
> families, NodePool limits, consolidation) — they're implemented in the
> `nodepool.yaml`/`values.yaml` in this repo. See the "Cost-lifecycle
> decisions" group in §2. (The separate one-page cost-lifecycle report
> deliverable lives at `docs/COST-LIFECYCLE-REPORT.md`, refreshed to the
> settled post-NAT64 steady-state.)

---

## §1 · My role vs. Claude's role

I owned the manifests and the deploy workflow shape; Claude generated the
YAML and the workflow steps, and I accepted each after I understood what it
did and why it fit *this* cluster.

**Manifests (EC2NodeClass / NodePool).** Before writing any YAML I read the
cluster and VPC modules to see what the manifests could rely on. The gaps
that actually affected us were the missing Karpenter discovery tags (on the
subnets and the node SG) and the missing VPC endpoints — both in the `eks`
and `vpc` modules — which I raised with their owners rather than working
around. I then directed the manifests to target the **permanent cluster's**
private-subnet model rather than whatever cluster was in front of us —
Claude's instinct was to make the YAML work on the current cluster; I chose
portable, tag-based selectors and `envsubst`-injected `CLUSTER_NAME` so the
same file serves dev/staging/prod.

**Deploy workflow.** `deploy-platform-tools.yaml` already existed — we only
added our Karpenter part to it. Claude drafted the Karpenter steps; I
directed the env-agnostic shape — deriving `CLUSTER_NAME` from
`ENVIRONMENT_STAGE` and building the controller role ARN from the account ID
the workflow already fetches, so the only surviving GitHub var is `IAM_ROLE`.
I also added the ECR pull-through pre-warm step so the no-NAT node never has
to reach `public.ecr.aws` for the controller image.

**Helm values refactor.** I directed splitting static, prod-safe config into
`values.yaml` (`controller.resources`, `settings.*`, image pinned by digest)
with only env-specific values via `--set` (role ARN, cluster name,
interruption queue, `replicas=1` for dev). *Evolved later (Story 1.4
cleanup):* `values.yaml` became the **dev base** the workflow deploys with
`-f` — `replicas: 1` moved into it (out of `--set`) — and I added
`values-staging.yaml` / `values-prod.yaml` overlays (`replicas: 2`; prod also
bumps `controller.resources`), defined for completeness even though only dev
is wired into the workflow.

**Vendoring the chart.** Story 1.4's acceptance criteria require the chart
"vendored locally," so installing from `oci://public.ecr.aws/karpenter/...`
at deploy time wouldn't satisfy it. I `helm pull`ed 1.12.1 verbatim into
`karpenter/chart/` (22 files, no subchart deps) and switched the workflow to
install from that local path (dropping `--version` and the now-obsolete
`helm registry logout`). Proven a no-op the way I prove all of these:
`helm template` of the remote chart vs the local path — with the same
`-f`/`--set` flags — rendered byte-identical, the live controller never
rolled (same pod, 0 restarts, leader lease held), and the pinned digest was
unchanged.

**Migration + follow-up.** On the `eks-dev → ubuntu-dev-cluster` cutover I
reversed the EC2NodeClass instance-profile model for the no-NAT network *(see
terraform-infra memoir for the IAM side)*, and most recently I diagnosed why
Karpenter went dark after the interface VPC endpoints were replaced with
NAT64+DNS64, then flipped `isolatedVPC` now that the pricing API is
reachable. Claude ran the kubectl/AWS queries; the diagnosis and the
restart-vs-reconfigure call were mine.

---

## §2 · Decisions I made

**1. Tag-based selectors over hardcoded IDs in the EC2NodeClass.** IDs are
environment-specific and change on every cluster recreate; the
`karpenter.sh/discovery: <cluster>` selector is portable. Hardcoded IDs would
make the manifest a temp-cluster artifact, not portable code. Trade-off:
the manifest can't provision until the discovery tags exist on the cluster's
subnets and node SG — documented as a coordination dependency.

**2. `envsubst` to inject `CLUSTER_NAME` at deploy time.** Keeps the manifest
free of hardcoded names while working in both CI and local testing. The
EC2NodeClass stays a template; the workflow renders it per environment.

**3. Permanent-cluster manifest over a temp-cluster adaptation.** Adding
`associatePublicIPAddress: true` and ID selectors would have produced
temp-cluster-only code. I kept the permanent cluster's private-subnet model and used a
single, clearly-commented `associatePublicIPAddress: true` *only* as a
temporary `eks-dev` accommodation (public subnets only), to be removed on the
permanent cluster. Trade-off: one topology-specific field on the temp
cluster, documented so it isn't carried forward.

**4. (Migration) `instanceProfile` field over `role` in the EC2NodeClass —
reversed my earlier `eks-dev` choice.** On `eks-dev` I used the Karpenter-v1
recommended `role:` field (Karpenter manages the profile). On the no-NAT
IPv6 `ubuntu-dev-cluster` that fails: managing the profile means calling the
global, IPv4-only `iam.amazonaws.com`, which has no VPC endpoint and times
out. Switched to `instanceProfile:` pointing at the pre-created
`karpenter-node-<cluster>` profile so Karpenter makes zero IAM calls.
Trade-off: the profile name is now load-bearing convention shared with
terraform-infra. *The network constraint flipped the decision — right for
`eks-dev`, wrong for `ubuntu-dev-cluster`.* **Relaxed under NAT64:** IAM is
now reachable, so the network reason is moot — but we keep `instanceProfile`
anyway for least-privilege (the controller never needs IAM-write).

**5. (Migration) Derive cluster name + controller role ARN in-workflow —
dropped two GitHub vars.** Once the `ubuntu-<stage>-cluster` naming settled,
`vars.CLUSTER_NAME` and `vars.KARPENTER_CONTROLLER_ROLE_ARN` were redundant
indirection. `CLUSTER_NAME` derives from `ENVIRONMENT_STAGE`; the role ARN is
built in the `run:` shell (not `env:`, which can't call `sts
get-caller-identity` — so `env:` would have meant hardcoding the account
number). Only `vars.IAM_ROLE` survives. Verified by re-running: rendered
values matched the old vars exactly before I deleted them. Trade-off: a
cluster rename is now a one-line workflow edit instead of a var change —
worth it to remove two drift sources.

**6. Pin the controller image by digest + serve it via the ECR pull-through
cache.** At the time, the no-NAT node couldn't reach `public.ecr.aws` (IPv4
public internet, no route), so the workflow pre-warms the image into the
private `ecr-public/` pull-through cache once under the CI role; nodes only
read it. The image is pinned by the 1.12.1 multi-arch index digest so it's
identical across envs (re-resolve on any version bump). **Relaxed under
NAT64:** `public.ecr.aws` is now reachable, so the pull-through is no longer
*required* — but I kept it as a cost optimization (image layers ride the free
S3 gateway endpoint instead of incurring NAT data-processing charges), and
the digest pin still matters. Consequence I socialized to the team: every app
image should still come from private ECR or the pull-through cache.

**7. (Follow-up) `settings.isolatedVPC: false` for live pricing over NAT64.**
With the interface endpoints gone and NAT64 covering IPv4-only AWS APIs, the
pricing API is now reachable — so `isolatedVPC: true` (static pricing) was
both obsolete and leaving cost accuracy on the table. Flipped to `false` so
Karpenter uses live spot/on-demand pricing for selection/consolidation, and
rewrote the now-wrong "no-NAT / no pricing endpoint" comments to match. Will
flip back only if NAT64 egress is ever removed.

### Cost-lifecycle decisions

*These are the core cost-lifecycle calls — all in `nodepool.yaml`. Decisions
#6 (pull-through as a cost optimization) and #7 (`isolatedVPC: false` for live
pricing) above are also part of this thread.*

**8. Spot-first with on-demand fallback (`capacity-type: ["spot",
"on-demand"]`).** Cost is the priority in dev, so Karpenter prefers spot (the
cheapest capacity); but listing on-demand too means pods still schedule when
spot is unavailable in an AZ instead of going `Pending`. The baseline ASG
already provides stable on-demand for the platform tools, so app workloads can
lean spot. Trade-off: occasional spot interruptions — Karpenter drains and
reschedules via the SQS interruption queue *(see terraform-infra memoir)* —
acceptable in dev with no uptime SLA. (Note: an earlier draft said "100%
spot"; the shipped NodePool keeps on-demand as a fallback for resilience.)

**9. Instance family: `t3.medium` + `t3a.medium`, amd64-only.** The app
workloads are lightweight microservices that don't need m-family sizing.
Matching the baseline ASG's family keeps workload sizing consistent, and
adding the AMD `t3a` variant gives both a cheaper spot price and a second pool
for spot-capacity diversification. Trade-off: higher risk of spot exhaustion
if t3/t3a are both constrained in an AZ — acceptable in dev; widen the family
list if pods start going `Pending`.

**10. NodePool cost ceiling: `limits` cpu `20` / memory `80Gi`.** A hard cap
on how far the NodePool can scale, so a runaway workload or a bad deploy can't
provision unbounded spend in a closely-watched dev account.
Trade-off: workloads beyond the cap stay `Pending` rather than scaling — that
guardrail is the point.

**11. Consolidation: `WhenEmptyOrUnderutilized`, `consolidateAfter: 5m`.**
Cost-first, so the aggressive policy (bin-pack and remove *underutilized*
nodes, not just empty ones) keeps idle spend low; the 5-minute window absorbs
short-lived churn so consolidation doesn't thrash on bursty workloads.
Trade-off: more pod movement from bin-packing — acceptable in dev. Verified
end-to-end (§4): after a test workload was deleted, the idle NodeClaims
drained and disappeared on the 5-minute timer.

---

## §3 · What Claude got wrong

**Assumed Karpenter would never touch instance profiles (the `role` vs.
`instanceProfile` saga).** The original assumption was that pre-creating the
profile in Terraform meant Karpenter just consumed it — but the installed
Karpenter version used the `role` field, so it tried to *create* the profile
at runtime and every node launch failed. We first fixed it by granting the
full IAM-write set; then, on the no-NAT cluster, that whole approach was
unworkable (no IAM reachability) and we reverted to the `instanceProfile`
field. *Lesson: the EC2NodeClass `role` vs. `instanceProfile` field decides
who owns the profile lifecycle — and the cluster's network reachability can
veto the "recommended" choice. (See terraform-infra memoir for the policy
side.)*

**Nodes couldn't pull `public.ecr.aws` on the no-NAT cluster.** The first
manifests assumed the controller image would pull from the public registry —
unreachable from a node with only a private IPv4 and no internet route.
Surfaced as `ImagePullBackOff`; resolved with the ECR pull-through cache +
pre-warm. *Lesson: on a no-NAT cluster, "where does this image come from" is
a design question, not a default.* (Under the later NAT64 design
`public.ecr.aws` became reachable, so the cache is now a cost choice rather
than a hard requirement — see §2 #6.)

**`CreateFleet` blamed the manifest; the real cause was a duplicate VPC with
colliding discovery tags.** After the manifests were verified good, node
provisioning silently stopped: every NodeClaim failed with `CreateFleet`
*"the subnets ... belong to different networks."* The instinct was to suspect the
EC2NodeClass selectors or a manifest regression. The actual cause was outside
this repo entirely — an unintended **second** VPC, also named `ubuntu-dev`
(`vpc-02a8033a79090a84e`, same `10.1.0.0/16` CIDR, empty), had its subnets and a
duplicate `ubuntu-dev-cluster-nodes-sg` tagged
`karpenter.sh/discovery: ubuntu-dev-cluster`. The tag-based selector — the right
call in §2 #1 — was now resolving subnets and a security group across **two**
VPCs, so Karpenter couldn't build a single-network fleet. Mitigated by removing
the discovery tag from the 4 orphan resources (the real cluster VPC is
`vpc-029dc342a8deff9eb`); the durable fix (delete the orphan VPC + scope the
discovery tagging) is pending in terraform-infra. *Lesson: a discovery-tag
selector is only as correct as the tags are unique — if the same
`karpenter.sh/discovery` value lands on resources in more than one VPC, the
selector silently widens and `CreateFleet` fails on the network mismatch, not on
anything in the manifest. And the mitigation is fragile: if Terraform ends up
managing those tags, the manual untag reverts on the next apply, so the fix has
to live in the tagging code, not in a console edit.*

---

## §4 · What I verified, and how

**Platform-tools workflow end-to-end on `eks-dev` first.** Ran the deploy and
resolved four runtime blockers in sequence — `SharedGHATerraformRole` missing
its EKS access entry, the controller role missing IAM instance-profile perms,
subnets/node-SG missing the `karpenter.sh/discovery` tag, and nodes not
joining because `eks-dev` is public-subnet-only (the temporary
`associatePublicIPAddress`). After the fixes: EC2NodeClass `Ready`, NodePool
`Ready`, a node provisioned on demand, test workload `Running`. Testing on
the throwaway cluster first kept these failures off the permanent one.

**Post-migration checks on `ubuntu-dev-cluster`.** Confirmed the EC2NodeClass
uses the clean private-subnet manifest (no `associatePublicIPAddress`); the
controller pod runs on an ASG baseline node, not a Karpenter node
(`kubectl get nodes -l karpenter.sh/nodepool=default` returns none); a test
workload produced `t3.medium` + `t3a.medium` spot NodeClaims across AZs;
deleting it drained both NodeClaims on the consolidation timer; and pods
served from the private pull-through cache reached `Running` — proving the
no-NAT image path.

**(Follow-up) NAT64 outage diagnosis and recovery.** When the controller
went dark (every AWS call `i/o timeout` to `64:ff9b::` NAT64 addresses), I
confirmed the network was actually fine by checking a neighbor pod (argocd on
the same node, same /80 prefix, reaching IPv4-only github.com over NAT64) and
verifying the route/SG/NACL/DNS64 all permitted the traffic — then fixed it
with a single controller restart (stale SDK keep-alive connections to the
deleted endpoints). Re-ran the full smoke test on NAT64: `CreateFleet`/
`RunInstances` launched real spot instances, nodes joined `Ready`, pods
pulled `public.ecr.aws` images (now reachable via NAT64) and ran, then all
NodeClaims consolidated away.

**(Follow-up) `isolatedVPC=false` verified live.** After the deploy: the
`providers.pricing` controller now starts workers (it's skipped entirely when
`isolatedVPC=true`), the `ISOLATED_VPC` env var is gone, zero pricing/EC2/SQS
errors, and EC2NodeClass/NodePool stayed `Ready`. A green workflow alone
wasn't the proof — the pricing-controller behavior was.

---

## §5 · What I'd do differently next time

- **Target the permanent cluster's architecture from the start; accommodate
  the temp cluster with one clearly-marked field.** Tag-based selectors + `envsubst`
  kept the manifest reusable; the one `associatePublicIPAddress` exception was
  contained and removed cleanly. Keep that discipline.
- **Test on the throwaway cluster before the permanent one.** The four
  runtime blockers were all caught on `eks-dev` in isolation.
- **After a reachability change, restart the controller before debugging
  config.** The NAT64 outage looked like broken networking/permissions; it
  was a stale connection pool in a pod that predated the change. A neighbor
  pod proved the network was healthy; a 30-second restart fixed it. Reach for
  that test first.
- **Keep config comments tied to current reality.** The `isolatedVPC: true`
  comment still described the "no-NAT / no pricing endpoint" world long after
  NAT64 changed it — stale comments cost the next person (or future-me) real
  debugging time. When the architecture changes, change the comments in the
  same pass.

---

## How to use this document later

The night before an interview, pick **one** incident from §3 or §4 and
rehearse it in **STAR** format (~90 seconds out loud). Strongest single
story: the NAT64 outage in §4 — the fix (restart) was trivial, but the
*diagnosis* (proving the network was fine via a neighbor pod, then reading
the NAT64-timeout signal) is what shows judgment under a "production is down"
situation.