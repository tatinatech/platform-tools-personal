# Cluster Services Conventions

How an app-delivery team requests a **certificate**, a **DNS record**, and a **secret** on the
shared cluster-services layer. The principle: declare *intent* (an HTTPRoute, a
SecretProviderClass) — don't hand-provision infrastructure.

**Cluster:** `ubuntu-dev-cluster` · **Gateway:** `team-gateway` (ns `platform-tools`) ·
**Zone:** `312ubuntu.com`

---

## Namespace model (read this first)

| Object | Lives in | Owner |
|---|---|---|
| `team-gateway`, the wildcard cert, cert-manager, external-dns | `platform-tools` | platform |
| CSI driver + AWS provider | `kube-system` | platform |
| Your `HTTPRoute`, `SecretProviderClass`, `ServiceAccount`, synced Secret | **your app namespace** | you |

"My cert won't attach" and "my SecretProviderClass isn't found" are almost always a namespace
mistake. Your route attaches to the Gateway *across* namespaces (the Gateway allows routes from
all namespaces); your SecretProviderClass and ServiceAccount must be in *your* namespace.

---

## 1. Requesting a DNS record

**You declare:** a hostname under `*.312ubuntu.com` on an HTTPRoute attached to `team-gateway`.

```yaml
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: <app>
  namespace: <your-namespace>
spec:
  parentRefs:
    - name: team-gateway
      namespace: platform-tools
  hostnames:
    - <app>-ubuntu-dev.312ubuntu.com
  rules:
    - matches: [{ path: { type: PathPrefix, value: / } }]
      backendRefs: [{ name: <your-service>, port: <port> }]
```

**What happens:** external-dns reads the hostname off the HTTPRoute and creates a dual-stack
**A + AAAA alias** to the ALB, plus a TXT ownership record. No annotation, no console action.

**Do not:** create a Route53 record by hand. external-dns only manages records carrying its
ownership TXT; a hand-made record (e.g. a manual CNAME) will *not* be adopted — external-dns
won't clobber a record it doesn't own — so your name stays hardcoded. If one exists, delete it
and let external-dns create the managed record.

---

## 2. Requesting HTTPS

**You declare:** nothing extra. Attaching the HTTPRoute (step 1) under `*.312ubuntu.com` is the
whole request.

**What happens:** TLS terminates at the shared Gateway using the wildcard `*.312ubuntu.com`
certificate. Your backend serves plain HTTP; the Gateway handles TLS.

**Why there's no per-app cert annotation:** the Gateway is fronted by an AWS ALB, which serves
certificates from ACM only — it ignores a listener's `certificateRefs` and per-app
`cert-manager.io` annotations don't apply. The wildcard is issued by cert-manager (DNS-01),
imported into ACM, and pinned on the listener once, by platform. You get HTTPS for free by
being under the wildcard.

---

## 3. Requesting a secret

Move app config out of a plain Kubernetes Secret into AWS Secrets Manager, read via the CSI
driver. Four pieces, all in **your** namespace except the IAM role:

**a. Store the secret in Secrets Manager** under your app's prefix, as JSON:

```
<app>/ubuntu/dev/app-config   →   { "KEY_A": "...", "KEY_B": "..." }
```

Keep DB-credential secrets (component fields owned by rotation) **separate** from app-config
(the flat keys your app reads), even under the same prefix — so DB rotation can't overwrite app
config.

**b. An IAM role** scoped to your secret, trusting your app's ServiceAccount subject:

- trust subject: `system:serviceaccount:<your-namespace>:<your-sa>`
- read (`GetSecretValue` + `DescribeSecret`) on your secret only.

**c. A ServiceAccount** in your namespace, annotated with that role ARN, and set as
`serviceAccountName` on your workload. The SA name **must** match the role's trust subject.

**d. A SecretProviderClass** in your namespace that extracts the keys and syncs them to a
Kubernetes Secret for env-var consumption:

```yaml
apiVersion: secrets-store.csi.x-k8s.io/v1
kind: SecretProviderClass
metadata:
  name: <app>-db-csi
  namespace: <your-namespace>
spec:
  provider: aws
  parameters:
    objects: |
      - objectName: "<app>/ubuntu/dev/app-config"
        objectType: "secretsmanager"
        jmesPath:
          - { path: "KEY_A", objectAlias: "KEY_A" }
          - { path: "KEY_B", objectAlias: "KEY_B" }
  secretObjects:
    - secretName: <app>-db-csi
      type: Opaque
      data:
        - { objectName: KEY_A, key: KEY_A }
        - { objectName: KEY_B, key: KEY_B }
```

Then in the deployment: mount the CSI volume **and** read the synced Secret as env vars
(same env var names as before, so behaviour is unchanged).

**Two rules that bite if ignored:**

- **You must mount the CSI volume even if you only read env vars.** The synced Secret only
  exists while a pod mounts the volume. No mount → no synced Secret → the pod can't read its
  config.
- **It's fail-closed.** A bad mount (wrong IAM, wrong secret name, wrong SA) stalls the rollout
  rather than starting the app with blank config. A stalled rollout *is* the safe failure —
  check `kubectl describe pod` for the mount error.

---

## Quick reference

| Need | You declare | Result |
|---|---|---|
| DNS record | hostname on an HTTPRoute on `team-gateway` | external-dns writes A+AAAA+TXT |
| HTTPS | nothing — be under `*.312ubuntu.com` | wildcard at the Gateway terminates TLS |
| Secret | SM secret + IAM role + SA + SecretProviderClass (+ volume mount) | CSI syncs it into a K8s Secret for env use |
