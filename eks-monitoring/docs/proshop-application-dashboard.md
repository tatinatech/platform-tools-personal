# ProShop — Application Metrics Dashboard

Operational documentation for the **ProShop — Application Metrics** Grafana dashboard
(`uid: proshop-app`), covering how it was built, every panel and its query, how to
maintain it, and how it is provisioned as code.

- **Dashboard UID:** `proshop-app`
- **Grafana URL:** https://grafana-ubuntu-dev.312ubuntu.com/d/proshop-app/proshop
- **Data source:** Prometheus (`uid: PBFA97CFB590B2093`)
- **Scrape job:** `proshop` (target: `proshop-backend` pod, `:5000/metrics`)
- **Repo artifacts:**
  - `grafana/dashboards/proshop-app.json` — dashboard model (source of truth)
  - `grafana/dashboards/build_proshop_dashboard.py` — generator that produces the JSON

> ✅ **Provisioning note.** This dashboard is provisioned *as code* through the
> `grafana-dashboards` ConfigMap (`grafana/templates/dashboards-configmap.yaml`), in line
> with the repo's rule *"Do NOT hand-click dashboards in the UI."* It is recreated on every
> Grafana deploy and survives pod restarts / reinstalls — there is no manual import step.
> The `proshop-app.json` model is embedded under `data:` in that ConfigMap (see
> [§7 GitOps provisioning](#7-gitops-provisioning)). Edit the dashboard by regenerating the
> JSON and re-embedding it, never by hand-clicking in Grafana.

---

## 1. Objective

Provide an at-a-glance operational view of the ProShop backend: request traffic,
error rates, and Node.js runtime health (CPU, memory, event-loop lag, GC, file
descriptors).

## 2. Environment & access

| Component | Location |
|---|---|
| Cluster | `arn:aws:eks:us-east-1:383585068161:cluster/ubuntu-dev-cluster` |
| ProShop backend | namespace `proshop`, deploy `proshop-backend`, svc `proshop-backend:5000` |
| Prometheus | namespace `monitoring`, svc `prometheus-service:9090` |
| Grafana | namespace `monitoring`, svc `grafana-grafana:80` |
| Grafana admin secret | `kubectl get secret grafana-admin-secret -n monitoring` (keys: `admin-user`, `admin-password`) |

Local access during development (port-forwards):

```bash
kubectl port-forward -n monitoring svc/grafana-grafana 3001:80      # Grafana  → localhost:3001
kubectl port-forward -n monitoring svc/prometheus-service 9090:9090 # Prometheus → localhost:9090
```

## 3. Metric discovery

ProShop is a **Node.js (`prom-client`) app**. The scrape target was confirmed healthy
in Prometheus (`/api/v1/targets` → job `proshop`, `up`). The endpoint exposes:

### Custom application metric

| Metric | Type | Labels |
|---|---|---|
| `http_requests_total` | counter | `method`, `route`, `status`, `app=proshop`, `service=proshop-backend`, `instance`, `job=proshop` |

Observed routes include `/`, `/metrics`, `/top`, `/api/products`, `/api/products/top`, and
**`/api/orders`** (`status=201` on a successful order). Observed statuses: `200`, `201`, `304`, `500`.

> **Important:** the label is **`status`** (not `status_code`). The `/api/orders` route now
> reports correctly (since the 2026-06-21 fix — see [§8 Findings](#8-findings--observations));
> earlier captures showed only `/`, `/metrics`, `/top` because order successes were mislabelled
> `route="/"`.

### Standard `prom-client` runtime metrics (used by the dashboard)

`process_cpu_seconds_total`, `process_cpu_user_seconds_total`,
`process_cpu_system_seconds_total`, `process_resident_memory_bytes`,
`process_open_fds`, `process_max_fds`, `process_start_time_seconds`,
`nodejs_heap_size_total_bytes`, `nodejs_heap_size_used_bytes`,
`nodejs_external_memory_bytes`, `nodejs_eventloop_lag_{mean,p90,p99}_seconds`,
`nodejs_active_handles_total`, `nodejs_active_requests_total`,
`nodejs_gc_duration_seconds_{sum,count,bucket}`.

> **Limitation:** there is **no HTTP request-duration histogram** (e.g.
> `http_request_duration_seconds_bucket`). Latency percentiles (p50/p95/p99 per route)
> are therefore **not possible** until the backend adds a `prom-client` Histogram. See
> [§9 Next steps](#9-next-steps).

## 4. Dashboard layout

14 panels across 3 collapsible rows. Auto-refresh **30s**, default window **last 1–3h**.
All queries are filtered by `job="proshop"`.

### Row 1 — Overview (stat tiles)

| Panel | Query |
|---|---|
| **Request Rate** (`reqps`) | `sum(rate(http_requests_total{job="proshop"}[5m]))` |
| **Error Rate (5xx)** (`%`, red≥5, yellow≥1) | `100 * sum(rate(http_requests_total{job="proshop",status=~"5.."}[5m])) / clamp_min(sum(rate(http_requests_total{job="proshop"}[5m])), 0.0001)` |
| **Success Rate (2xx/3xx)** (`%`, green≥99) | `100 * sum(rate(http_requests_total{job="proshop",status=~"[23].."}[5m])) / clamp_min(sum(rate(http_requests_total{job="proshop"}[5m])), 0.0001)` |
| **Uptime** (`s`) | `time() - process_start_time_seconds{job="proshop"}` |

`clamp_min(..., 0.0001)` avoids divide-by-zero when there is no traffic.

### Row 2 — HTTP Traffic

| Panel | Query |
|---|---|
| **Request Rate by Status** (stacked) | `sum(rate(http_requests_total{job="proshop"}[5m])) by (status)` |
| **Request Rate by Route** | `sum(rate(http_requests_total{job="proshop"}[5m])) by (route)` |
| **Requests by Method** (donut) | `sum(rate(http_requests_total{job="proshop"}[5m])) by (method)` |
| **5xx Error Rate by Route** (stacked) | `sum(rate(http_requests_total{job="proshop",status=~"5.."}[5m])) by (route)` |
| **Total Requests by Route & Status** (table) | `sum(http_requests_total{job="proshop"}) by (route, status)` |

### Row 3 — Node.js Runtime & Resources

| Panel | Queries (refId) |
|---|---|
| **CPU Usage (cores)** | A `rate(process_cpu_seconds_total{job="proshop"}[5m])` · B `rate(process_cpu_user_seconds_total…)` · C `rate(process_cpu_system_seconds_total…)` |
| **Memory** (`bytes`) | A `process_resident_memory_bytes` · B `nodejs_heap_size_used_bytes` · C `nodejs_heap_size_total_bytes` · D `nodejs_external_memory_bytes` |
| **Event Loop Lag** (`s`) | A `nodejs_eventloop_lag_p99_seconds` · B `…_p90_seconds` · C `…_mean_seconds` |
| **Active Handles & Requests** | A `nodejs_active_handles_total` · B `nodejs_active_requests_total` |
| **GC Time & File Descriptors** | A `rate(nodejs_gc_duration_seconds_sum[5m])` · B `process_open_fds` · C `process_max_fds` |

*(all metrics carry `{job="proshop"}`)*

## 5. How it is provisioned (as code)

The source of truth is `grafana/dashboards/proshop-app.json`, generated by
`build_proshop_dashboard.py`. That JSON is embedded into the `grafana-dashboards`
ConfigMap and provisioned automatically on every Grafana deploy — see
[§7 GitOps provisioning](#7-gitops-provisioning) for the wiring. To change the dashboard:

```bash
# 1. (re)generate the dashboard JSON
python3 grafana/dashboards/build_proshop_dashboard.py   # writes grafana/dashboards/proshop-app.json

# 2. re-embed it under data: in grafana/templates/dashboards-configmap.yaml
#    (escape Grafana {{ ... }} legend tokens for Helm — see §7), commit on a
#    feature/** branch, and let CI deploy. Do NOT hand-click in the UI.
```

The generator hard-codes the Prometheus data-source UID `PBFA97CFB590B2093`; confirm it
still matches the live data source if Grafana is ever reinstalled:

```bash
GUSER=$(kubectl get secret grafana-admin-secret -n monitoring -o jsonpath='{.data.admin-user}' | base64 -d)
GPASS=$(kubectl get secret grafana-admin-secret -n monitoring -o jsonpath='{.data.admin-password}' | base64 -d)
kubectl port-forward -n monitoring svc/grafana-grafana 3001:80 &
curl -s -u "$GUSER:$GPASS" http://localhost:3001/api/datasources \
  | python3 -c "import sys,json;[print(d['name'],d['uid'],d.get('isDefault')) for d in json.load(sys.stdin)]"
```

> **Local preview only (optional).** During development you *may* push the generated JSON
> to a port-forwarded Grafana via the HTTP API (`POST /api/dashboards/db`, `overwrite=true`)
> to eyeball a change before committing. This is a throwaway preview — the ConfigMap remains
> the source of truth, and any API-pushed copy is overwritten on the next provisioning sync.

## 6. The refId bug (fixed)

**Symptom.** After the first push, the five multi-query runtime panels (CPU, Memory,
Event Loop Lag, Active Handles, GC) showed a red error triangle and **"No data"**, while
all single-query panels rendered correctly.

**Diagnosis.** The data was fine — every metric returned values in Prometheus *and*
through Grafana's `/api/ds/query` proxy. The fault was structural: the generator's target
helper hard-coded `"refId": "A"` on **every** target. Single-query panels had one `A` (no
problem); multi-query panels ended up with **multiple targets all sharing `refId "A"`**.
Grafana rejects colliding refIds within a panel, producing the error + "No data".

**Fix.** Assign sequential refIds (`A`, `B`, `C`, …) per panel. In
`build_proshop_dashboard.py`, the `ts()` builder now does:

```python
for i, t in enumerate(targets):
    t["refId"] = chr(65 + i)
```

Re-pushed as version 2; all 14 panels now render. **Takeaway:** every target in a
multi-query panel must have a unique `refId`.

## 7. GitOps provisioning

The dashboard is provisioned as code: `proshop-app.json` lives under `data:` in
`grafana/templates/dashboards-configmap.yaml` (a sibling of `cluster-overview.json`,
`slo-panel.json`, `versus-app.json`, `prometheus-self.json`) and is recreated on every
Grafana deploy. The `grafana-dashboards` ConfigMap is labelled `grafana_dashboard: "1"`
and read on startup via `dashboardsConfigMaps` in `values.yaml`, so no values change is
needed to surface it.

To edit it, regenerate the JSON (§5) and re-embed it under the `proshop-app.json` key:

```yaml
  proshop-app.json: |
    <contents of grafana/dashboards/proshop-app.json, indented under the key>
```

Because the ConfigMap is a Helm template, **escape any Grafana `{{ ... }}` legend tokens**
as the embedded dashboards do — e.g. `{{ "{{status}}" }}` — so Helm does not try to
interpret them. (The generator emits raw `{{status}}`; those must be escaped when moved
into the chart.) Then commit on a `feature/**` branch and open a PR (min. 3 approvals;
deploy via GitHub Actions — no manual `helm upgrade` to the shared cluster).

## 8. Findings & observations

- **ProShop `GET /` returns HTTP 500 for ~86% of requests** (≈14k 500s vs. a handful of
  200/304). The dashboard surfaces this on **Error Rate (5xx)** and **5xx Error Rate by
  Route**. This is an application bug, not a monitoring artifact — worth investigating in
  `proshop-backend` logs.
- **ProShop order SLO — now tracking ✅ (resolved 2026-06-21).** The gauge was previously empty
  for two reasons, both fixed: (1) the panel/rule label was corrected from `status_code` to the
  real label **`status`**; and (2) order successes were mislabelled `route="/"` instead of
  `route="/api/orders"` because the middleware read `route: req.path` **inside**
  `res.on('finish')`, where Express had already rewritten the path to the router-relative `/`
  for the async `/api/orders` sub-router. **Diana fixed the app** (`backend/server.js`,
  `feature/3.3-ubuntu-proshop-k8s` commit `e1961f7`: `const route = req.originalUrl.split('?')[0]`
  captured up front) and redeployed (image tag `e1961f7…`). Verified live: successful orders now
  carry `route="/api/orders", status="201"`, `slo:proshop_order_success_rate:ratio_rate5m`=1.0,
  error budget ~74% intact. Scraping is configured by static `scrape_configs` in
  `prometheus/templates/prometheus-configmap.yaml` (no ServiceMonitors).

## 9. Next steps

- **Add request-duration histogram** to `proshop-backend` (`prom-client` Histogram, e.g.
  `http_request_duration_seconds`) to unlock p50/p95/p99 latency panels.
- **Alerting:** add a rule for sustained 5xx > 5% (Alertmanager routing lives in
  `alertmanager/templates/config.yaml`).
- ~~**Reconcile SLO queries** with actual metric labels/routes~~ — **done 2026-06-21** (see §8).

## 10. Tooling note — Chrome DevTools MCP

Visual verification of the dashboard was done with the **Chrome DevTools MCP** server,
installed during this work:

- Installed Node.js (Homebrew) — required by the server (`npx`).
- Registered at user scope:
  `claude mcp add chrome-devtools --scope user -- /opt/homebrew/bin/npx -y chrome-devtools-mcp@latest`
  (written to `~/.claude.json`).
- The server drives its **own** persistent Chrome profile (not your everyday browser); it
  logged into Grafana once with the admin credentials and that session persists.
- Grafana's server-side PNG render endpoint (`/render`) is **not** available on this
  install ("No image renderer available/installed"), so screenshots must go through the
  browser/MCP, not the render API.
