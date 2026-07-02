# EKS Monitoring — Prometheus, Grafana & SLOs

**Owner:** Elena Furtuna Pinar | **Ticket:** MRP25CUBUN-6 | **Epic:** 2 — Observability

---

## Overview

This folder is the Helm-based monitoring stack for the 312school Ubuntu cohort EKS cluster
(`arn:aws:eks:us-east-1:383585068161:cluster/ubuntu-dev-cluster`). It deploys **three
independent, locally-vendored Helm charts** — Prometheus, Alertmanager, and Grafana — each as
its own `helm upgrade --install` step in the `deploy-platform-tools.yaml` workflow.

**Prometheus and Grafana are self-authored raw manifests**, not the `kube-prometheus-stack` /
`grafana` upstream charts and **not** the Prometheus Operator. That was a deliberate choice
(see `WORKING-WITH-AI.md` Decision 6): owning the raw templates means scraping is plain
`scrape_configs`, SLO rules are a native `rule_files` ConfigMap, and Alertmanager config is
native `alertmanager.yml` — no CRDs, no Operator magic. **Alertmanager** is the one chart that
still vendors an upstream dependency (`prometheus-community/alertmanager`), kept because it is
small and well-bounded.

## Architecture

```
eks-monitoring/
├── prometheus/                  # self-managed Prometheus (appVersion 2.52.0)
│   ├── Chart.yaml               #   no dependencies
│   ├── values.yaml + values-{dev,staging,prod}.yaml
│   └── templates/
│       ├── prometheus-statefulset.yaml       # the server (securityContext fsGroup 65534)
│       ├── prometheus-configmap.yaml         # prometheus.yml — ALL scrape_configs (static, K8s SD)
│       ├── prometheus-rules-configmap.yaml   # slo-rules.yml (recording + burn-rate alerts)
│       ├── prometheus-service.yaml           # ClusterIP prometheus-service:9090
│       ├── prometheus-headless-service.yaml
│       ├── prometheus-serviceaccount.yaml
│       ├── prometheus-clusterrole.yaml       # cluster-wide read for service discovery
│       └── prometheus-clusterrolebinding.yaml
│
├── grafana/                     # self-managed Grafana (appVersion 11.1.4)
│   ├── Chart.yaml               #   no dependencies
│   ├── values.yaml + values-{dev,staging,prod}.yaml
│   ├── dashboards/proshop-app.json          # source of truth + build_proshop_dashboard.py
│   └── templates/
│       ├── grafana-deployment.yaml
│       ├── grafana-configmap.yaml            # datasources (Prometheus + CloudWatch) + grafana.ini
│       ├── dashboards-configmap.yaml         # dashboards-as-code: cluster-overview, slo-panel, proshop-app
│       ├── grafana-secretproviderclass.yaml  # CSI: syncs admin creds from Secrets Manager
│       ├── grafana-serviceaccount.yaml       # IRSA annotation for CloudWatch
│       ├── grafana-service.yaml              # ClusterIP grafana-grafana:80
│       └── httproute.yaml                    # Gateway API HTTPRoute (attaches to team-gateway)
│
└── alertmanager/                # wraps upstream prometheus-community/alertmanager v1.12.0
    ├── Chart.yaml / Chart.lock  #   the only chart with a vendored dependency
    └── values.yaml + values-{dev,staging,prod}.yaml   # alertmanager.config holds route/receivers
```

### Data flow

```
cluster (apiserver, nodes, cadvisor, pods, service-endpoints) ┐
proshop  /metrics  (Node.js prom-client)                      ├─► Prometheus ─► Grafana ─► dashboards + SLO panels
versus   /metrics  (django-prometheus)                        ┘       │
                                                                      └─► Alertmanager (routing owned by Story 2.3)
CloudWatch (ALB, AWS-managed resources) ──────────────────────────────► Grafana (2nd datasource, via IRSA)
```

Prometheus scrapes every 30s. Grafana reads **both** Prometheus and CloudWatch so AWS-managed
resources appear alongside cluster metrics in the same dashboards.

### How app metrics reach Prometheus (the scrape contract)

There are **no ServiceMonitors**. Each app gets a static job in `prometheus-configmap.yaml`
using `kubernetes_sd_configs` (role: endpoints), gated by `.Values.scrapeTargets.<app>.enabled`.
For a target to be kept, the app team's **Service** must satisfy:

| Requirement | proshop | versus |
|---|---|---|
| Namespace | `proshop` | `versus` |
| Service label `app:` | `proshop-backend` | `versus-backend` |
| A port **named `metrics`** | required | required |
| Pod serves `/metrics` on that port | required | required |

This repo owns the scrape side; the app repos own the Service label + named `metrics` port.
If an app's metrics vanish from Grafana, check that Service contract first.

---

## How to reach Grafana

- **External:** Gateway API `HTTPRoute` (`grafana/templates/httproute.yaml`) attaches to the
  shared `team-gateway` (`platform-tools` ns) and serves `.Values.gateway.host` —
  `grafana-ubuntu-dev.312ubuntu.com` in dev. **Access is restricted two ways (defense-in-depth):**
  (1) a **WAFv2 source-IP allowlist** on the shared ALB — host-scoped, `Block` mode, **enforcing**
  (verified actively blocking via CloudWatch `BlockedRequests` through 2026-06-26; allowlist = home
  IPv4 `/32` + IPv6 `/64`); and (2) **Grafana authentication** — login required, no anonymous access /
  no sign-up (`grafana/templates/grafana-configmap.yaml`), admin creds from Secrets Manager via CSI.
  ⚠️ Caveat: `main` commit `adb95a4` disabled the **ALB controller's** WAF feature on this IPv6-only
  cluster, so the WebACL association is now **unmanaged** — it still enforces but could be dropped on
  an ALB recreate/reconcile (re-run `grafana/waf/apply.sh` to restore). See `grafana/waf/README.md`.
- **Local (dev):**
  ```bash
  kubectl port-forward -n monitoring svc/grafana-grafana 3000:80      # → http://localhost:3000
  kubectl port-forward -n monitoring svc/prometheus-service 9090:9090 # → http://localhost:9090
  ```
- **Credentials:** K8s secret `grafana-admin-secret`, synced from AWS Secrets Manager
  (`ubuntu/dev/grafana-admin`) by the CSI `SecretProviderClass` — never committed.
  ```bash
  kubectl get secret grafana-admin-secret -n monitoring \
    -o jsonpath='{.data.admin-user}' | base64 -d
  ```

> **HTTPS status:** Grafana currently answers over the gateway's `:80` listener. HTTPS is
> blocked on the shared `team-gateway` gaining a `:443` listener + ACM cert (Story 1.5). When
> that lands, set `root_url = https://…` in `grafana-configmap.yaml` and add `sectionName: https`
> to the HTTPRoute's `parentRefs`. See the compliance section in the repo-root `CLAUDE.md`.

---

## How to run / deploy

Deployment is through GitHub Actions (`.github/workflows/deploy-platform-tools.yaml`) — three
sequenced steps (Prometheus → Alertmanager → Grafana). To reproduce locally against dev:

```bash
# 1. Prometheus (self-managed: StatefulSet + scrape config + rules in ConfigMaps; no deps)
helm upgrade --install monitoring eks-monitoring/prometheus \
  --namespace monitoring --create-namespace \
  -f eks-monitoring/prometheus/values.yaml \
  -f eks-monitoring/prometheus/values-dev.yaml --wait --timeout 5m

# 2. Alertmanager (the only chart with a vendored dependency)
helm dependency update eks-monitoring/alertmanager
helm upgrade --install alertmanager eks-monitoring/alertmanager \
  --namespace monitoring --create-namespace \
  -f eks-monitoring/alertmanager/values.yaml \
  -f eks-monitoring/alertmanager/values-dev.yaml --wait --timeout 3m

# 3. Grafana (self-managed: Deployment + dashboards/datasources as ConfigMaps)
helm upgrade --install grafana eks-monitoring/grafana \
  --namespace monitoring --create-namespace \
  -f eks-monitoring/grafana/values.yaml \
  -f eks-monitoring/grafana/values-dev.yaml --wait --timeout 3m

kubectl get pods -n monitoring
```

`values-staging.yaml` / `values-prod.yaml` exist for all three charts for completeness; the
workflow only applies the `-dev` overlay today (`ENVIRONMENT_STAGE: dev`).

### Dashboards are code

All dashboards live in `grafana/templates/dashboards-configmap.yaml` and are provisioned on
Grafana startup (`dashboards.yaml` provider → `/var/lib/grafana/dashboards`). **Do not
hand-click dashboards in the UI.** To add/change one, edit the ConfigMap (escape any Grafana
`{{token}}` legend as `{{ "{{token}}" }}` so Helm doesn't interpret it) and ship via PR.
The `proshop-app` dashboard is generated by `grafana/dashboards/build_proshop_dashboard.py`;
its operational reference is `docs/proshop-application-dashboard.md`.

---

## SLO definitions

Two application SLOs are defined. The recording rules and burn-rate alerts live in
`prometheus/templates/prometheus-rules-configmap.yaml` (`slo-rules.yml`, 30s interval); the
Grafana panels are in the `slo-panel` dashboard.

> **Why these apps:** Proshop (Diana, MRP25CUBUN-11) and Versus (Nikita, MRP25CUBUN-9) were
> chosen. The weather backend was excluded from primary SLO ownership because it proxies two
> external APIs (Geocoding + OpenWeatherMap), so its latency/freshness is partly outside the
> team's control and hard to set a defensible target for.

### SLO 1 — Proshop order success rate (availability)

| Field | Value |
|---|---|
| User journey | User completes a checkout (`POST /api/orders`) |
| SLI | Proportion of `/api/orders` requests returning HTTP 2xx |
| Target | **99.5%** over a rolling 30-day window |
| Error budget | 0.5% (~3.6 h/month) |

Recorded rules (note: label is **`status`**, and there is **no `method`** label — both were
corrected against Diana's real `prom-client` output):

```promql
# slo:proshop_order_success_rate:ratio_rate30d
sum(rate(http_requests_total{app="proshop", route="/api/orders", status=~"2.."}[30d]))
/ sum(rate(http_requests_total{app="proshop", route="/api/orders"}[30d]))

# slo:proshop_order_error_budget_remaining:ratio
1 - ((1 - slo:proshop_order_success_rate:ratio_rate30d) / 0.005)
```

**Burn response:** budget >50% → no action · 50% burned → `ProshopOrderSLOBudget50PercentBurned`
(warning), investigate + post in team channel · 100% burned →
`ProshopOrderSLOBudgetExhausted` (critical), freeze non-critical proshop deploys, open incident.

Synthetic order traffic is generated by `slo-traffic/proshop-order-gen.yaml` (authenticated
journey → real `POST /api/orders` 201s).

**Tracking ✅** (since 2026-06-21). Live order successes are now correctly labelled
`route="/api/orders", status="201"`; `slo:proshop_order_success_rate:ratio_rate5m` reads 1.0 and
the error budget is ~74% intact. Synthetic order traffic comes from
`slo-traffic/proshop-order-gen.yaml` (authenticated journey → real `POST /api/orders` 201s).

> **History — the label fix that unblocked this.** The gauge was previously empty because Proshop's
> `prom-client` middleware read `route: req.path` **inside** `res.on('finish')`: for requests handled
> by an async mounted sub-router (`app.use('/api/orders', orderRoutes)`), Express had rewritten
> `req.path` to the router-relative `/` by the time `finish` fired, so every successful order landed
> on `route="/"` instead of `route="/api/orders"`. Diana fixed it in `backend/server.js`
> (`feature/3.3-ubuntu-proshop-k8s`, commit `e1961f7`) by snapshotting the path up front —
> `const route = req.originalUrl.split('?')[0]` at the top of the middleware (`req.originalUrl` is
> never rewritten) — and redeployed (image tag `e1961f7…`). The SLO definition was left faithful
> throughout, so it started tracking with **no rule change**. (Versus needed the analogous label
> fix; see SLO 2.)

### SLO 2 — Versus category listing latency

| Field | Value |
|---|---|
| User journey | User opens the app and sees the comparison categories (`GET /api/v1/categories/`) |
| SLI | Proportion of requests completing within 800ms (p99) |
| Target | **99%** under 800ms over a rolling 30-day window |
| Error budget | 1% |

```promql
# slo:versus_categories_p99_latency:histogram_quantile5m
histogram_quantile(0.99, sum by (le) (
  rate(django_http_requests_latency_seconds_by_view_method_bucket{
    app="versus", view="categories-list"}[5m])))
```

**Tracking ✅** against live + synthetic traffic (`slo-traffic/versus-load-gen.yaml`): p99 ≈ 1.8s
currently — above the 800ms target, so the SLO reads as breaching. The view label is
**`categories-list`** (django-prometheus' value), corrected from the initial `CategoryListViewSet`
guess — that mismatch was why this gauge was previously empty.

**Burn response:** p99 <800ms → healthy · 800ms–1.2s → investigate (DB query / serializer) ·
>1.2s → `VersusCategoriesLatencySLOBreached` (warning), open issue on Versus repo, check MySQL
plans.

800ms is from Google's RAIL model (1s = the threshold users notice). Both targets are starting
points to be re-tuned after a week of real traffic.

---

## Cross-team dependencies

| Dependency | Owner | Notes |
|---|---|---|
| EKS cluster | Story 1.1 | `ubuntu-dev-cluster` (IPv6-only — Alertmanager gossip disabled) |
| GitHub Actions OIDC IAM role | Story 1.2 (Hanna) | also patched `alb-controller-irsa` for the gateway |
| `team-gateway` (Gateway API) + 443/cert | Story 1.3 / 1.5 | external URL + HTTPS depend on this |
| Grafana admin secret in Secrets Manager | this ticket | `ubuntu/dev/grafana-admin`, synced via CSI |
| CloudWatch IAM role | this ticket (ad-hoc) | `grafana-cloudwatch-role-ubuntu` (IRSA on the SA) |
| App `/metrics` — proshop | Diana (2.1→2.2) | `prom-client`. ✅ Router-relative `route` label bug **fixed & deployed** (commit `e1961f7`, 2026-06-21) — order SLO now tracks |
| App `/metrics` — versus | Nikita (2.1→2.2) | `django-prometheus` |
| Alertmanager routing | Story 2.3 | deployed here with placeholder; 2.3 PRs against `alertmanager.config` |

---

## Why Prometheus + Grafana (not Datadog)

Free and open-source; runs in-cluster so no metrics leave; pull-based scrape + labels + PromQL
map directly onto how Kubernetes exposes metrics; scrape config, alert rules, and dashboards all
live in this repo as reviewable code. Datadog is a legitimate paid SaaS but out of budget and
scope here.

## Resources

- [Prometheus configuration](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)
- [Gateway API](https://gateway-api.sigs.k8s.io/)
- [Secrets Store CSI driver (AWS provider)](https://secrets-store-csi-driver.sigs.k8s.io/)
- [Google RAIL model](https://web.dev/rail/) · [Google SRE Workbook — SLOs](https://sre.google/workbook/implementing-slos/)
- [prom-client (Node.js)](https://github.com/siimon/prom-client) · [django-prometheus](https://github.com/korfuri/django-prometheus)
