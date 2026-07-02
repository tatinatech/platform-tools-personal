# Grafana source-IP allowlist (WAFv2)

Restricts `grafana-ubuntu-dev.312ubuntu.com` to an allowlisted source IP **without**
affecting the other teams that share the `team-gateway` ALB.

> **✅ Status (2026-06-26): ENFORCING.** WebACL `grafana-allowlist` exists, is **associated with
> the shared ALB** (`k8s-platform-teamgate-…`), default action **Allow**, with rule
> `restrict-grafana-by-source-ip` in **Block** mode. Host byte-match decodes to
> `grafana-ubuntu-dev.312ubuntu.com`. **Verified actively blocking via CloudWatch
> `BlockedRequests`** — non-allowlisted hits blocked every day (e.g. 272 on 6-21, 11 on 6-25).
> Allowlist = IPv4 `98.226.249.49/32` + IPv6 `2601:243:385:2f90::/64` (Elena's home IP).
>
> **⚠️ Durability caveat — association is unmanaged.** A platform change (`main` commit `adb95a4`
> "Disable Shield, WAF, and WAFv2 on IPv6-only cluster", `aws-load-balancer-controller/values.yaml`)
> turned off the **ALB controller's** WAF feature (its IPv4-only WAF API hangs reconcile on the
> IPv6-only nodes). The WebACL + association created by `apply.sh` **survive and keep enforcing**,
> but the controller no longer *manages* them — so a controller reconcile or an ALB recreation could
> **drop the association** (nothing would re-apply it). Watch for that; the durable fix (`spec.wafV2`
> on the gateway `LoadBalancerConfiguration`) is now ignored by the controller, so re-running
> `apply.sh` is the recovery path if it ever drops.
>
> **Defense-in-depth:** Grafana auth is also hardened as a second layer — login required, no
> anonymous access, no sign-up (`grafana/templates/grafana-configmap.yaml` `[auth.anonymous]` /
> `[users]`), admin creds from Secrets Manager via CSI. Note: testing from the **allowlisted IP**
> returns `302 → /login` (auth layer), not `403` — to see the 403 you must hit it from a
> non-allowlisted IP. Home IPs are **dynamic**; if access breaks, refresh the allowlist (below).

## Why WAF (and not the SG / sourceRanges)

Grafana sits behind the **shared** `team-gateway` ALB (kafka, logging, proshop, versus,
weather all attach to it). Restricting the ALB security group or
`LoadBalancerConfiguration.sourceRanges` would lock out **every** team. A per-host allowlist
on a shared ALB is exactly what AWS WAFv2 is for: match the `Host` header, allow/deny by IP.

## What this creates

| Resource | Purpose |
|---|---|
| IP set `grafana-allowlist-v4` (IPV4) | the allowlisted IPv4 CIDRs (your IP) |
| IP set `grafana-allowlist-v6` (IPV6) | allowlisted IPv6 /128s — defaults to `::1/128` placeholder (matches no real client) |
| WebACL `grafana-allowlist` (REGIONAL, default **Allow**) | one rule: `Host == grafana host` **AND** source IP **NOT** in (v4 ∪ v6) → **Count/Block** |
| Association | WebACL → the shared ALB |

Default action is **Allow**, so any host that isn't the Grafana host (proshop, versus, …)
falls straight through — other teams are untouched.

## Usage

```bash
export AWS_PROFILE=312-dev            # admin on account 383585068161

# Enforce, auto-detecting THIS machine's current public IPv4 /32 + IPv6 /64:
MODE=Block bash apply.sh

# --- variations ---
# Observe-only first (logs matches, blocks nothing; check CloudWatch CountedRequests):
MODE=Count bash apply.sh
# Pin an explicit allowlist instead of auto-detect (space-separated CIDRs):
V4_CIDRS="1.2.3.4/32" V6_CIDRS="2601:abc:def:1234::/64" MODE=Block bash apply.sh
```

**Refresh after an IP change:** home IPs are dynamic, so if Grafana suddenly 403s, just
re-run `MODE=Block bash apply.sh` — it auto-detects your new IPv4/IPv6 and updates the
allowlist. Requires `AWS_PROFILE=312-dev`.

Config is via env vars at the top of `apply.sh`: `V4_CIDRS`, `V6_CIDRS`, `GRAFANA_HOST`,
`ACL_NAME`, `REGION`, `MODE`. **If `V4_CIDRS`/`V6_CIDRS` are unset they auto-detect** (current
public IPv4 → /32, IPv6 → /64; falls back to a `::1/128` placeholder if there's no IPv6 egress).
Idempotent — re-run to change the allowlist or mode.

## IPv6 / lock-out note

The ALB is **dualstack**, so the allowlist covers both your IPv4 /32 and IPv6 /64 (auto-detected).
IPv6 is allowlisted at /64 because home privacy addresses rotate within the prefix. Note: the
ALB's own IPv6 endpoints currently time out at the TCP level (a gateway-side dualstack issue,
not WAF), so browsers reach Grafana over the allowlisted IPv4 via Happy Eyeballs anyway.

## ⚠️ Durability — the cross-team seam

`apply.sh` calls `associate-web-acl` directly on the ALB. The **AWS Load Balancer Controller
owns that ALB** and can disassociate the WebACL on its next reconcile. The **durable**
association is on the gateway's `LoadBalancerConfiguration` (owned by the gateway team):

```yaml
# platform-tools/team-gateway  (gateway.k8s.aws/v1beta1 LoadBalancerConfiguration)
spec:
  wafV2:
    aclArn: arn:aws:wafv2:us-east-1:383585068161:regional/webacl/grafana-allowlist/<id>
```

Ask the gateway owner to add that block. Until then, re-run `apply.sh` if the association drops.

## Rollback

```bash
ALB_ARN=$(aws elbv2 describe-load-balancers --region us-east-1 \
  --query "LoadBalancers[?starts_with(LoadBalancerName,'k8s-platform-teamgate')].LoadBalancerArn|[0]" --output text)
aws wafv2 disassociate-web-acl --resource-arn "$ALB_ARN" --region us-east-1
# (optional) delete the WebACL + IP sets via `aws wafv2 delete-web-acl` / `delete-ip-set`
```

## Gotcha recorded

A `ByteMatchStatement.SearchString` nested inside a `--rules` JSON is a **blob** — the CLI
expects it **base64-encoded**. Passing the plain host string makes the CLI base64-*decode* it,
silently dropping `.` and `-` (the host became `grafanaubuntudev312ubuntucom` and matched
nothing). `apply.sh` base64-encodes the host. Verify after any change:

```bash
ACL_ID=$(aws wafv2 list-web-acls --scope REGIONAL --region us-east-1 --query "WebACLs[?Name=='grafana-allowlist'].Id" --output text)
aws wafv2 get-web-acl --name grafana-allowlist --scope REGIONAL --id "$ACL_ID" --region us-east-1 \
  --query 'WebACL.Rules[0].Statement.AndStatement.Statements[0].ByteMatchStatement.SearchString' --output text | base64 -d
# must print: grafana-ubuntu-dev.312ubuntu.com
```
