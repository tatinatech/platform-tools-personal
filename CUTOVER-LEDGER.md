# Cutover Ledger — Story 1.5

One row per app-delivery team migrated off manual cert / DNS / secret patterns onto the
shared cluster-services layer. "Migrated" means the hardcoded/manual pattern is gone and the
app reads the same config / serves the same routes through the shared layer.

**Cluster:** `ubuntu-dev-cluster` (EKS, us-east-1, acct `383585068161`)
**Shared zone:** `312ubuntu.com` · **Gateway:** `team-gateway` (ns `platform-tools`)

| App | Hostname → external-dns | Plain Secret → CSI | Manual/HTTP cert → cert-manager | PR | Status |
|---|---|---|---|---|---|
| **proshop** (3.3) | Manual Route53 **CNAME deleted** → external-dns adopted as dual-stack A+AAAA alias + ownership TXT | `proshop-db-secret` (Mongo URI/JWT/pagination) → CSI from `proshop/ubuntu/dev/app-config`, synced `proshop-db-csi`; old Secret deleted | Wildcard at Gateway (no per-app cert needed) | `feature/1.5-cluster-services-cutover` → `feature/3.3-ubuntu-proshop-k8s` | ✅ Done & verified |
| **versus** (3.1) | Already external-dns-managed (HTTPRoute on team-gateway) | external `versus-db-secret` (5 MySQL fields) → CSI from `versus-ubuntu-db-credentials`, synced `versus-db-csi`; old Secret deleted | Wildcard at Gateway | `feature/1.5-cluster-services-cutover` → `feature/STORY-3.1-versus-kubernetes` | ✅ Done & verified |
| **weather** (3.5) | HTTPRoute committed to chart (replaced an orphaned hand-applied route) → external-dns-managed | `weather-api-keys` (Google/forecast keys) → CSI from Secrets Manager, synced `weather-api-keys`; via app-owned IRSA | Wildcard at Gateway | Owned by 3.5; platform consolidated IAM | ✅ Done & verified |

> Replace the PR cells with the actual PR URLs/numbers before submission.

## Per-app verification notes

**proshop** — Verified the backend pod reaches Ready with `MONGO_URI`, `JWT_SECRET`,
`PAGINATION_LIMIT` present from the synced `proshop-db-csi` Secret, and the app answers `200`
over HTTPS. DNS: the pre-existing manual CNAME (no external-dns ownership TXT, so external-dns
would not adopt it) was deleted; external-dns then created the dual-stack A+AAAA alias to the
ALB plus ownership TXT records. Old plain Secret deleted by the app owner after verification.
Two SM secrets kept separate by design: `app-config` (the three app keys) and
`docdb-credentials` (DB component fields), so DB-credential rotation can't clobber app config.

**versus** — Was already on Gateway API (HTTPRoute on team-gateway, external-dns-managed,
TLS via wildcard), so only the secret migrated. IRSA role `versus-irsa-ubuntu-dev-cluster`
minted (trust subject `versus:versus`, scoped to the single `versus-ubuntu-db-credentials`
secret). The five `MYSQL_*` fields are consumed in both the `migrate` initContainer and the
main container; the CSI volume is mounted on both so the synced Secret materializes before
the migration runs. Verified pod Ready, migrate succeeded, all five env vars present; old
hand-applied `versus-db-secret` deleted.

**weather** — Implemented by the 3.5 owner. The live HTTPRoute had been hand-applied with no
source of truth in any repo; it is now committed to the weather chart. Two teams had
independently minted a weather IRSA role; consolidated to the app-owned `pod-weather-ubuntu`
(trust subject `weather-app:weather`, the namespace the app actually runs in) and **retired
the platform-side duplicate** (`weather-irsa-ubuntu-dev-cluster`) — confirmed via
`RoleLastUsed` that the app-owned role was the live one before deleting. Verified: pod Ready
~42h, synced `weather-api-keys` Secret present with both keys.

## Confirmation: no app's main carries a manual pattern

- No hardcoded TLS certificate — all three terminate at the shared Gateway wildcard.
- No hardcoded DNS — all three are external-dns-managed off their HTTPRoute (proshop's manual
  CNAME removed).
- No plain Kubernetes Secret for config — all three read from Secrets Manager via the CSI driver.
