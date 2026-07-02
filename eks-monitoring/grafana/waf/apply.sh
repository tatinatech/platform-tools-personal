#!/usr/bin/env bash
# =============================================================================
# eks-monitoring/grafana/waf/apply.sh
#
# Restrict the Grafana host to an allowlisted source IP at the SHARED team-gateway
# ALB, WITHOUT affecting other teams on the same ALB.
#
# Mechanism: a REGIONAL WAFv2 WebACL (default action = Allow) with a single rule
# that matches  Host == $GRAFANA_HOST  AND  source IP NOT in the allowlist, and
# blocks (or counts) it. Every other host on the ALB falls through to the default
# Allow, so proshop/versus/kibana/etc. are untouched.
#
# Idempotent: safe to re-run. Creates on first run, updates on subsequent runs.
#
# Rollout safety: deploy in MODE=Count first (blocks nothing, only emits CloudWatch
# metrics + sampled requests), confirm your own traffic is NOT counted as a match,
# then re-run with MODE=Block.
#
# Durability note: the AWS Load Balancer Controller owns the ALB. A direct
# `associate-web-acl` (done here) can be reverted by the controller on reconcile.
# The DURABLE association is `spec.wafV2` on the gateway's LoadBalancerConfiguration
# (platform-tools/team-gateway) — owned by the gateway team. See README.md.
#
# Requires: awscli v2, an identity with wafv2 + elasticloadbalancing read perms.
# =============================================================================
set -euo pipefail

REGION="${REGION:-us-east-1}"
ACL_NAME="${ACL_NAME:-grafana-allowlist}"
GRAFANA_HOST="${GRAFANA_HOST:-grafana-ubuntu-dev.312ubuntu.com}"
MODE="${MODE:-Count}"                 # Count | Block
# ALB that fronts the shared gateway (auto-discovered if not provided)
ALB_NAME_PREFIX="${ALB_NAME_PREFIX:-k8s-platform-teamgate}"

# Allowlist CIDRs. If V4_CIDRS / V6_CIDRS are unset, AUTO-DETECT this machine's current
# public IPv4 (/32) and IPv6 (/64) — so refreshing a changed home IP is just a re-run.
# Override either by exporting it (space-separated CIDRs), e.g. V4_CIDRS="1.2.3.4/32".
# IPv6 is allowlisted at /64 because home privacy addresses rotate within the prefix.
if [[ -z "${V4_CIDRS:-}" ]]; then
  _ip4="$(curl -4 -s -m 8 https://api64.ipify.org 2>/dev/null || true)"
  [[ "$_ip4" == *.* ]] || { echo "!! could not auto-detect public IPv4 — set V4_CIDRS explicitly" >&2; exit 1; }
  V4_CIDRS="$_ip4/32"; echo "   auto-detected IPv4: $V4_CIDRS" >&2
fi
if [[ -z "${V6_CIDRS:-}" ]]; then
  _ip6="$(curl -6 -s -m 8 https://api64.ipify.org 2>/dev/null || true)"
  if [[ "$_ip6" == *:* ]]; then
    V6_CIDRS="$(python3 -c 'import ipaddress,sys;print(ipaddress.ip_network(sys.argv[1]+"/64",strict=False))' "$_ip6")"
    echo "   auto-detected IPv6 /64: $V6_CIDRS" >&2
  else
    V6_CIDRS="::1/128"   # no IPv6 egress; placeholder (browsers fall back to allowlisted IPv4)
    echo "   no public IPv6 detected; using placeholder $V6_CIDRS" >&2
  fi
fi

if [[ "$MODE" != "Count" && "$MODE" != "Block" ]]; then echo "MODE must be Count or Block"; exit 1; fi
to_json_arr() { local out=""; for c in $1; do out="$out\"$c\","; done; echo "[${out%,}]"; }

echo ">> Region=$REGION  WebACL=$ACL_NAME  Host=$GRAFANA_HOST  Mode=$MODE"
echo ">> IPv4 allowlist: ${V4_CIDRS:-<none>}   IPv6 allowlist: ${V6_CIDRS:-<none>}"

# ---- 1. IP sets (one per address family; v6 may be empty so the OrStatement has 2 refs)
# logs go to stderr; ONLY the ARN is printed to stdout (captured by the caller)
upsert_ipset() {
  local name="$1" ver="$2" cidrs="$3"
  local existing; existing="$(aws wafv2 list-ip-sets --scope REGIONAL --region "$REGION" \
      --query "IPSets[?Name=='$name'].Id" --output text)"
  if [[ -z "$existing" ]]; then
    aws wafv2 create-ip-set --name "$name" --scope REGIONAL --region "$REGION" \
      --ip-address-version "$ver" --addresses $(echo "$cidrs") \
      --description "Grafana source-IP allowlist $ver" >/dev/null
    echo "   created ip-set $name" >&2
  else
    local lt; lt="$(aws wafv2 get-ip-set --name "$name" --scope REGIONAL --id "$existing" \
        --region "$REGION" --query LockToken --output text)"
    aws wafv2 update-ip-set --name "$name" --scope REGIONAL --id "$existing" --region "$REGION" \
      --lock-token "$lt" --addresses $(echo "$cidrs") >/dev/null
    echo "   updated ip-set $name" >&2
  fi
  aws wafv2 list-ip-sets --scope REGIONAL --region "$REGION" \
    --query "IPSets[?Name=='$name'].ARN" --output text
}
# create-ip-set requires >=0 addresses; pass empty safely
V4_ARN="$(upsert_ipset grafana-allowlist-v4 IPV4 "$V4_CIDRS")"
V6_ARN="$(upsert_ipset grafana-allowlist-v6 IPV6 "$V6_CIDRS")"
echo "   v4 set: $V4_ARN"
echo "   v6 set: $V6_ARN"

# ---- 2. Rule JSON (Host match AND NOT in allowlist) -> Count|Block
ACTION_BLOCK='{"Block":{}}'; ACTION_COUNT='{"Count":{}}'
[[ "$MODE" == "Block" ]] && RULE_ACTION="$ACTION_BLOCK" || RULE_ACTION="$ACTION_COUNT"
# A ByteMatchStatement SearchString nested in a --rules JSON is a BLOB: the CLI
# expects it base64-encoded (a plain string would be base64-DECODED, silently
# dropping '.' and '-'). Encode the host so WAF stores the real bytes.
HOST_B64="$(printf '%s' "$GRAFANA_HOST" | base64 | tr -d '\n')"
RULES="$(cat <<JSON
[
  {
    "Name": "restrict-grafana-by-source-ip",
    "Priority": 0,
    "Statement": {
      "AndStatement": { "Statements": [
        { "ByteMatchStatement": {
            "FieldToMatch": { "SingleHeader": { "Name": "host" } },
            "PositionalConstraint": "EXACTLY",
            "SearchString": "$HOST_B64",
            "TextTransformations": [ { "Priority": 0, "Type": "LOWERCASE" } ] } },
        { "NotStatement": { "Statement": { "OrStatement": { "Statements": [
            { "IPSetReferenceStatement": { "ARN": "$V4_ARN" } },
            { "IPSetReferenceStatement": { "ARN": "$V6_ARN" } }
        ] } } } }
      ] }
    },
    "Action": $RULE_ACTION,
    "VisibilityConfig": {
      "SampledRequestsEnabled": true,
      "CloudWatchMetricsEnabled": true,
      "MetricName": "restrict-grafana-by-source-ip"
    }
  }
]
JSON
)"
VIS='{"SampledRequestsEnabled":true,"CloudWatchMetricsEnabled":true,"MetricName":"grafana-allowlist"}'

# ---- 3. WebACL (default Allow so other hosts pass through)
ACL_ID="$(aws wafv2 list-web-acls --scope REGIONAL --region "$REGION" \
    --query "WebACLs[?Name=='$ACL_NAME'].Id" --output text)"
if [[ -z "$ACL_ID" ]]; then
  aws wafv2 create-web-acl --name "$ACL_NAME" --scope REGIONAL --region "$REGION" \
    --default-action '{"Allow":{}}' --rules "$RULES" --visibility-config "$VIS" \
    --description "Allowlist source IPs for $GRAFANA_HOST on the shared team-gateway ALB" >/dev/null
  echo "   created web-acl $ACL_NAME"
else
  LT="$(aws wafv2 get-web-acl --name "$ACL_NAME" --scope REGIONAL --id "$ACL_ID" \
      --region "$REGION" --query LockToken --output text)"
  aws wafv2 update-web-acl --name "$ACL_NAME" --scope REGIONAL --id "$ACL_ID" --region "$REGION" \
    --lock-token "$LT" --default-action '{"Allow":{}}' --rules "$RULES" --visibility-config "$VIS" >/dev/null
  echo "   updated web-acl $ACL_NAME (mode=$MODE)"
fi
ACL_ARN="$(aws wafv2 list-web-acls --scope REGIONAL --region "$REGION" \
    --query "WebACLs[?Name=='$ACL_NAME'].ARN" --output text)"
echo "   web-acl arn: $ACL_ARN"

# ---- 4. Associate to the shared ALB (interim; durable assoc = gateway spec.wafV2)
ALB_ARN="${ALB_ARN:-$(aws elbv2 describe-load-balancers --region "$REGION" \
    --query "LoadBalancers[?starts_with(LoadBalancerName, '$ALB_NAME_PREFIX')].LoadBalancerArn | [0]" \
    --output text)}"
if [[ -z "$ALB_ARN" || "$ALB_ARN" == "None" ]]; then
  echo "!! could not find ALB with name prefix $ALB_NAME_PREFIX — set ALB_ARN explicitly to associate"; exit 1
fi
echo "   alb: $ALB_ARN"
aws wafv2 associate-web-acl --web-acl-arn "$ACL_ARN" --resource-arn "$ALB_ARN" --region "$REGION"
echo ">> associated. mode=$MODE. Verify CloudWatch metric 'restrict-grafana-by-source-ip' then re-run with MODE=Block."
