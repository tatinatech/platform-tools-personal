# Karpenter

## Overview and Architecture

Karpenter is an open-source node autoscaler for Kubernetes. Instead of managing node groups, it provisions EC2 instances directly in response to pending pods and deprovisions them when no longer needed.

This deployment includes:
- **Karpenter controller** — installed via Helm into the `karpenter` namespace (version `1.12.1`)
- **EC2NodeClass** — defines how nodes are launched (AMI: AL2023, required for the IPv6-primary cluster; pre-provisioned `instanceProfile`; subnets; security groups; IMDSv2 with hop limit 2; encrypted gp3 root volume; instance types: `t3.medium`, `t3a.medium`)
- **NodePool** — defines workload constraints and consolidation behavior (consolidation window: 5 minutes)

The controller uses IRSA (IAM Roles for Service Accounts) via `karpenter-controller-<cluster-name>` to call AWS APIs for node provisioning.

## Prerequisites

The following must be in place in `terraform-infra-25c-ubuntu` before deploying:

- `karpenter-controller-<cluster-name>` IAM role with the Karpenter 1.12 controller permissions (EC2 incl. `ec2:DescribeInstanceStatus`, IAM, SQS, SSM)
- `karpenter-node-<cluster-name>` IAM role with EKS worker node policies, **plus a pre-provisioned instance profile of the same name** — the EC2NodeClass references it via `instanceProfile` (not `role`), so Karpenter does not create or manage the profile itself
- SQS interruption queue (`karpenter-<cluster-name>`)
- EventBridge rules for spot interruption, rebalance, instance state, and health events
- Subnets tagged with `karpenter.sh/discovery: <cluster-name>`
- Node security group tagged with `karpenter.sh/discovery: <cluster-name>`
- EKS access entry for `SharedGHATerraformRole` with `AmazonEKSClusterAdminPolicy`
- ECR pull-through cache rule for the `ecr-public/` prefix (so the controller image is served from private ECR over the free S3 path instead of pulling from `public.ecr.aws` over metered NAT64), and `ecr:*` on the CI deploy role

## How to Run/Execute

Karpenter is deployed automatically via the GitHub Actions workflow on push to `feature/**` or `main`.

To deploy manually:
```bash
# Pre-warm the controller image into the ECR pull-through cache. A pull BY TAG here
# (under a role with ecr:*) triggers the server-side import, so node pulls ride the
# free S3 path from private ECR instead of public.ecr.aws over metered NAT64.
AWS_REGION="us-east-1"
ENVIRONMENT_STAGE="dev"   # set per target environment: dev | staging | prod
CLUSTER_NAME="ubuntu-${ENVIRONMENT_STAGE}-cluster"
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
KARPENTER_CONTROLLER_ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/karpenter-controller-${CLUSTER_NAME}"
REGISTRY="${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "$REGISTRY"
docker pull "${REGISTRY}/ecr-public/karpenter/controller:1.12.1"

PULLTHROUGH="${REGISTRY}/ecr-public/karpenter/controller"
# Chart is vendored at karpenter/chart/ (installed from that local path, no public
# chart pull). Dev base config — incl. settings.isolatedVPC, settings.eksControlPlane,
# and replicas: 1 — comes from karpenter/values.yaml via -f (staging/prod have their
# own values-<env>.yaml overlays, not deployed here); only the env-specific values
# derived from the account/cluster are passed via --set.
helm upgrade --install karpenter karpenter/chart \
  --namespace karpenter --create-namespace \
  -f karpenter/values.yaml \
  --set "serviceAccount.annotations.eks\.amazonaws\.com/role-arn=${KARPENTER_CONTROLLER_ROLE_ARN}" \
  --set settings.clusterName="${CLUSTER_NAME}" \
  --set settings.interruptionQueue="karpenter-${CLUSTER_NAME}" \
  --set controller.image.repository="${PULLTHROUGH}" \
  --set controller.image.tag="1.12.1" \
  --set controller.image.digest="sha256:61c1872a00f6eb4ba89d830d359d4c61757d0239a89ecfb748d609a9a81ea1f2" \
  --wait

envsubst < karpenter/ec2nodeclass.yaml | kubectl apply -f -
kubectl apply -f karpenter/nodepool.yaml
```

To verify:
```bash
kubectl get pods -n karpenter
kubectl get ec2nodeclass
kubectl get nodepool
kubectl get nodeclaims
```

## Smoke test / demo

`karpenter/karpenter-test.yaml` is a throwaway Deployment (5 × pause pods, 1 CPU / 1Gi
each) whose only job is to request more capacity than the cluster has spare, forcing the
pods `Pending` so Karpenter provisions a node. The pause image is pulled from the private
ECR pull-through cache (`ecr-public/eks-distro/kubernetes/pause:3.9`, already warm) so it
rides the free S3 gateway path, not metered NAT64.

```bash
# Apply, then watch a spot node get provisioned (~40-45s to Ready)
kubectl apply -f karpenter/karpenter-test.yaml
kubectl get nodeclaims,nodes -w

# (optional) watch the controller's provisioning decision
kubectl logs -n karpenter deploy/karpenter -f

# Tear down — the now-empty node is consolidated away after the NodePool's
# consolidateAfter window (5m)
kubectl delete -f karpenter/karpenter-test.yaml
```

## Issues

### 1. GitHub Actions role missing EKS access entry — RESOLVED on `ubuntu-dev-cluster`
`SharedGHATerraformRole` was not in the EKS access entries, causing `kubectl`/`helm` to fail with "Kubernetes cluster unreachable" (added manually on `eks-dev`). On `ubuntu-dev-cluster` the workflow connects successfully, so the access entry is present; access entries are Terraform-managed there (`access-entries.tf`). *Confirm `SharedGHATerraformRole` is included in that file.*

### 2. Karpenter controller missing IAM instance profile permissions — RESOLVED
`karpenter-controller-<cluster-name>` was missing `iam:GetInstanceProfile` and related instance profile permissions. Fixed by adding them to the controller policy in `terraform-infra-25c-ubuntu`.

### 3. Subnets missing discovery tag — RESOLVED
Subnets were missing the `karpenter.sh/discovery: <cluster-name>` tag (tagged manually on `eks-dev`). On `ubuntu-dev-cluster` the tags are Terraform-managed and confirmed present — the EC2NodeClass resolves all 3 subnets.

### 4. Node security group missing discovery tag — RESOLVED
The node security group was missing the `karpenter.sh/discovery: <cluster-name>` tag (tagged manually on `eks-dev`). On `ubuntu-dev-cluster` it's Terraform-managed and confirmed present — the EC2NodeClass resolves the nodes SG.

### 5. Nodes provisioned but not joining the cluster — RESOLVED (cluster migration)
On `eks-dev` (public subnets only), Karpenter-provisioned nodes launched without public IPs and could not reach the EKS API endpoint. The temporary fix was `associatePublicIPAddress: true` on the EC2NodeClass. This is now **removed** — the new IPv6-primary cluster uses private subnets with an egress-only internet gateway, so nodes reach the API and the internet over IPv6 without public IPv4.

### 6. SharedGHATerraformRole missing SQS and EventBridge permissions — RESOLVED
Terraform plan failed because the role lacked `sqs:*` and `events:*` permissions needed to manage the Karpenter interruption queue and EventBridge rules. Added to the GHA policy in Terraform (`terraform-infra-25c-ubuntu`).

### 7. Karpenter controller missing `ec2:DescribeInstanceStatus` — RESOLVED
After the 1.4 → 1.12 upgrade the controller logged `UnauthorizedOperation` on `ec2:DescribeInstanceStatus` (used for instance health-check / node-repair; non-blocking for provisioning). Added to the `karpenter-controller-<cluster-name>` policy in Terraform and restarted the controller.

### 8. Node provisioning blocked — `karpenter.sh/discovery` tag on a duplicate VPC — MITIGATED
`CreateFleet` failed with `UnfulfillableCapacity: Security group sg-... and subnet subnet-... belong to different networks`, so no Karpenter nodes could launch. Root cause: a **second, empty VPC also named `ubuntu-dev` with the same `10.1.0.0/16` CIDR** (`vpc-02a8033a79090a84e`, 0 instances — a leftover from a duplicate Terraform apply) had its subnets and `ubuntu-dev-cluster-nodes-sg` tagged with `karpenter.sh/discovery: ubuntu-dev-cluster`, the same value as the real cluster VPC (`vpc-029dc342a8deff9eb`). The discovery selector matched **both** VPCs, so Karpenter paired an SG from one with a subnet from the other.

**Stopgap:** the `karpenter.sh/discovery` tag was removed from the 4 orphan resources in `vpc-02a8…` (`subnet-024c972475fd75af9`, `subnet-0df8ccf378bc1d6eb`, `subnet-05f8ec3d74574ab24`, `sg-090de6c1d7604db41`) so the selector resolves to the cluster VPC only.

**Durable fix (pending, terraform-infra):** remove the orphan `vpc-02a8…` through the state that created it, and scope the `karpenter.sh/discovery` tagging + VPC `Name` so two environments can't collide on the same cluster-name value. If Terraform manages those tags, the stopgap above will be reverted on the next apply, so the lasting fix must go through Terraform.

### 9. Karpenter controller `iam:ListInstanceProfiles` 403 (log noise) — RESOLVED
The controller's `instanceprofile.garbagecollection` reconciler called `iam:ListInstanceProfiles`, which the controller policy intentionally omitted (the EC2NodeClass uses a pre-provisioned `instanceProfile`, so Karpenter never creates or garbage-collects profiles). Non-blocking for provisioning, but it logged an `AccessDenied` (403) every ~16 min. Fixed by adding `iam:ListInstanceProfiles` (resource `*`, read-only — the action can't be resource-scoped) to the `karpenter-controller-<cluster-name>` policy in `terraform-infra-25c-ubuntu` (`modules/karpenter-iam/controller.tf`, sid `ListInstanceProfilesForGC`). Verified on `ubuntu-dev-cluster` (2026-06-19): the 403s appear only in the controller pod's first ~6 min while the IAM change propagated, then stop entirely — 0 `AccessDenied`/403 and 0 errors of any level in the following hour.

## Resources

- [Karpenter Documentation](https://karpenter.sh/docs/)
- [Karpenter AWS Provider](https://github.com/aws/karpenter-provider-aws)
- [EC2NodeClass Reference](https://karpenter.sh/docs/concepts/nodeclasses/)
- [NodePool Reference](https://karpenter.sh/docs/concepts/nodepools/)
