# Working with AI — `MRP25CUBUN-1.5` Cluster Services (platform-tools)

*Author: Sergii. Story assigned: June 3rd, 2026, Story completed: June 19th, 2026.
Cluster: `ubuntu-dev-cluster` (us-east-1, `383585068161`). Repo:
`platform-tools-25c-ubuntu`, branch `feature/1.5-cluster-services`.*

> This memoir covers the platform-tools slice of Story 1.5 — the cluster-services
> manifests (cert-manager, external-dns, CSI), the TLS-listener handoff onto 1.3's
> Gateway, and the per-app cutovers. The IAM/Terraform slice is in the
> terraform-infra memoir of the same name.

## §1 · My role vs. Claude's role

I owned every design decision the ticket calls mine — the ACME challenge type, the
single-wildcard model, the external-dns source/ownership config, the secret-injection
model, the cutover sequencing — and I reviewed every manifest and Claude Code prompt
before anything ran. Claude was the technical mentor and the repo/cluster reader: it
read actual branch and cluster state before advising, drafted the Helm values, the
SecretProviderClasses, and the CC prompts I executed, and surfaced gotchas. The cluster-services installs deploy automatically via the GitHub Actions workflow on push
(`helm upgrade --install` / `kubectl apply`, no approval gate); the genuinely manual actions
(the ACM import, the Route53 CNAME deletion, and all verification) I ran myself. Claude never
committed or pushed — I gated everything that reached the workflow by reviewing before push. The most valuable thing
it did was refuse to trust my own summary notes and instead read ground truth, which is
how the biggest mistakes got caught (§3).

## §2 · Decisions I made

**DNS-01 vs HTTP-01 for ACME.** Options: HTTP-01 (LE reaches a solver pod inbound) or
DNS-01 (write a TXT record to Route53). On an IPv6-primary cluster behind a dual-stack
ALB, inbound reachability is the exact fragility that bit Story 1.3, and HTTP-01 can't do
wildcards. I chose DNS-01. Trade-off accepted: cert-manager needs Route53 write access,
and issuance now depends on outbound egress to LE + Route53 (which surfaced the
NAT64/DNS64 blocker).

**Explicit ACM ARN pin vs hostname discovery.** Once I learned the ALB serves from ACM
(§3), I had to choose how the controller finds the cert. Options: let it discover by
hostname, or pin the ARN on the LoadBalancerConfiguration. I pinned the ARN. Trade-off:
slightly less "automatic," but deterministic on a shared account (discovery attaches
"whatever matches `*.312ubuntu.com`") and it lets the controller's ACM grant shrink to
`acm:DescribeCertificate` on one ARN instead of `ListCertificates` across all.

**Separate vs merged Secrets Manager secrets (proshop).** The proshop owner offered to
merge the app keys into the existing `docdb-credentials` secret. I asked for a separate
`app-config` secret instead. Trade-off: one more secret to manage, in exchange for not
parking app config inside a DB-credentials secret that AWS rotation could overwrite, and
honest naming (a JWT secret doesn't belong in a "docdb-credentials" object).

**New synced-Secret name vs reuse (proshop).** The synced K8s Secret could reuse the old
name `proshop-db-secret` (zero deployment diff) or take a new name. I used
`proshop-db-csi`. Trade-off: a small deployment diff (repoint the secretKeyRefs), to
avoid a driver-synced Secret colliding with the still-present hand-applied Secret of the
same name.

**cert-manager-issued + ACM import vs pure ACM.** To serve HTTPS at the ALB I could have
requested an ACM-issued cert and dropped cert-manager from the path, or kept cert-manager
as issuer and imported its wildcard into ACM. I kept cert-manager. Trade-off: I own a
manual re-import on renewal (imported ACM certs don't auto-renew), which I consciously
deferred as disproportionate for a dev cluster — in exchange for honoring the acceptance
criterion ("served by a cert-manager-issued certificate") and keeping cert-manager
meaningful to the story.

## §3 · What Claude got wrong

**It told me proshop's DNS was already done.** When scoping the proshop cutover, Claude
said the DNS leg was handled by external-dns. I checked the live Route53 zone myself and
found proshop resolving through a **hardcoded CNAME**
(`proshop-ubuntu-dev.312ubuntu.com → k8s-platform-teamgate-…elb.amazonaws.com`, TTL 300)
with **no external-dns ownership TXT** — while every other app on the Gateway had
`aaaa-…`/`cname-…` TXT records tagged `external-dns/owner=25c-ubuntu-dev-cluster`. So
external-dns had never adopted it (it won't clobber a record it doesn't own), and the
hostname was still hardcoded — exactly what the cutover removes. Claude had trusted a
summary note instead of the zone. Fix: delete the manual CNAME so external-dns creates the
managed dual-stack alias. *Evidence: the Route53 zone export; the missing ownership TXT.*

**The certificateRefs design was built on a wrong assumption.** The TLS listener
referenced the cert-manager Secret via `tls.certificateRefs`, assuming the controller
would read it. It doesn't — the AWS Load Balancer Controller ignores `certificateRefs`
and serves only from ACM. The controller log was unambiguous: *"Unable to discover certs
for listener on gateway platform-tools/team-gateway with protocol:port HTTPS:443 …
AccessDeniedException … not authorized to perform: acm:ListCertificates."* That single
line proved the controller never looked at the Secret — it went straight to ACM. I
confirmed it from the controller's own behaviour before re-architecting (import to ACM,
pin by ARN). *Evidence: the `aws-load-balancer-controller` reconcile log.*

**It under-specified the secret cutovers until I pushed.** The first framing of the
proshop cutover would have synced only `MONGO_URI`; reading the deployment myself showed
the backend also reads `JWT_SECRET` and `PAGINATION_LIMIT` as env vars — dropping those
would have broken auth. Same pattern on versus, where the deployment reads five `MYSQL_*`
fields in **both** the `migrate` initContainer and the main container. A "sync only the
obvious key" cutover would have silently broken each app. *Evidence: the proshop and
versus deployment manifests.*

## §4 · What I verified, and how

**HTTPS end to end.** After importing the wildcard to ACM, pinning the ARN, and the IAM
grant landing, I confirmed on the cluster: the Gateway `Accepted: True` / both listeners
`Programmed` at generation 2 with `attachedRoutes: 6`; the controller log showing
`created listener … 443 … a50ada2f4e9ac04c` with no further ACM `AccessDenied`; `openssl
s_client` returning `issuer= /C=US/O=Let's Encrypt/CN=YR1`, `notBefore Jun 15 … notAfter
Sep 13` (matching the wildcard's validity, proving it's the cert-manager cert on the ALB);
and `curl -sSI` returning `HTTP/2 200` from the app (h2 only negotiates over TLS). A green
workflow proved none of this — the `openssl` issuer line is what actually closed the
criterion.

**The CSI env-var path** — the smoke test only proved the **file** mount, so I treated the
env path as unproven until proshop ran in production. Verified per app: pod reaches Ready
(fail-closed — a bad mount stalls the rollout), the synced Secret exists
(`proshop-db-csi`, `versus-db-csi`, `weather-api-keys` with the right key count), and the
expected env vars are present inside the container.

**proshop DNS adoption.** After deleting the manual CNAME I confirmed external-dns created
the dual-stack A + AAAA alias to the ALB plus the ownership TXT records, and the app still
served `200` — i.e. the hostname is now on the shared layer, not hardcoded.

**The egress blocker (NAT64/DNS64).** The cluster is IPv6-primary; pods couldn't reach
IPv4-only AWS endpoints. I diagnosed it with a control pod and DNS lookups (Route53 had no
AAAA; Let's Encrypt was dual-stack and worked), which is why DNS-01 outbound and the CSI
mount both depended on the Story 4.2 networking fix.

## §5 · What I'd do differently next time

I'd **read ground truth before accepting "done"** — the proshop DNS miss happened because
a summary said "resolves" and that got read as "migrated." The live zone is one command
away. I'd also **prove the hardest path first**: the CSI smoke test validated the file
mount, which told me nothing about the env-var sync path every app actually uses — I
should have proven `secretObjects` + env sync up front rather than discovering it was the
real risk at cutover time. And I'd start a `CLAUDE.md` with the cluster's hard facts (OIDC
id, hosted zone, the ALB-serves-from-ACM rule) so a fresh session doesn't re-derive them.
The habit I'm keeping: make the AI argue both sides of a decision before I pick — it's
why I can defend the DNS-01, ARN-pin, and separate-secret calls instead of just having
made them.

---

## How to use this document later

The night before an interview, pick **one** incident from §3 or §4 and rehearse it in
STAR format. The strongest one here is the ALB/ACM finding: HTTPS wouldn't come up, the
log pointed at an ACM permission, and the real cause was an architectural assumption
(the ALB doesn't read Kubernetes Secrets) — re-architected to import-and-pin, verified by
the cert issuer the ALB presents. ~90 seconds, Situation → Task → Action → Result.
