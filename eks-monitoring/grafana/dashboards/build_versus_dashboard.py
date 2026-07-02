import json

# Versus (Django / django-prometheus) application dashboard generator.
# Mirrors build_proshop_dashboard.py but uses Django metric names.
DS = {"type": "prometheus", "uid": "PBFA97CFB590B2093"}
JOB = 'job="versus"'

def ts(id, title, x, y, w, h, targets, unit="short", desc="", stack=False, fillOpacity=10):
    for i, t in enumerate(targets):       # unique refIds per panel (A, B, C, ...)
        t["refId"] = chr(65 + i)
    return {
        "id": id, "type": "timeseries", "title": title, "description": desc,
        "datasource": DS, "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "fieldConfig": {"defaults": {"unit": unit, "custom": {
            "drawStyle": "line", "lineInterpolation": "smooth", "lineWidth": 2,
            "fillOpacity": fillOpacity, "showPoints": "never", "spanNulls": True,
            "stacking": {"mode": "normal" if stack else "none", "group": "A"}},
            "color": {"mode": "palette-classic"}}, "overrides": []},
        "options": {"legend": {"displayMode": "table", "placement": "bottom",
                    "calcs": ["lastNotNull", "max", "mean"]},
                    "tooltip": {"mode": "multi", "sort": "desc"}},
        "targets": targets,
    }

def expr(q, legend="", instant=False):
    return {"datasource": DS, "expr": q, "legendFormat": legend, "refId": "A", "instant": instant}

def stat(id, title, x, y, w, h, q, unit="short", desc="", thresholds=None, colorMode="value", decimals=None, graphMode="area"):
    field = {"unit": unit, "color": {"mode": "thresholds"}}
    if decimals is not None: field["decimals"] = decimals
    field["thresholds"] = {"mode": "absolute", "steps": thresholds or [{"color": "green", "value": None}]}
    return {"id": id, "type": "stat", "title": title, "description": desc, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "fieldConfig": {"defaults": field, "overrides": []},
        "options": {"colorMode": colorMode, "graphMode": graphMode, "justifyMode": "auto",
            "textMode": "auto", "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}},
        "targets": [expr(q, "", instant=True)]}

def row(id, title, y):
    return {"id": id, "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}

REQ = f'django_http_requests_total_by_view_transport_method_total{{{JOB}}}'
RESP = f'django_http_responses_total_by_status_total{{{JOB}}}'
LAT_VIEW = 'django_http_requests_latency_seconds_by_view_method_bucket'
LAT_ALL = 'django_http_requests_latency_including_middlewares_seconds_bucket'

panels = []

# ---- Overview ----
panels.append(row(100, "Overview", 0))
panels.append(stat(1, "Request Rate", 0, 1, 6, 4, f'sum(rate({REQ}[5m]))', unit="reqps", decimals=2,
    desc="Total Django HTTP requests per second"))
panels.append(stat(2, "Error Rate (5xx)", 6, 1, 6, 4,
    f'100 * (sum(rate({RESP[:-1]},status=~"5.."}}[5m])) or vector(0)) / clamp_min(sum(rate({RESP}[5m])), 0.0001)',
    unit="percent", decimals=2, colorMode="background",
    thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 1}, {"color": "red", "value": 5}],
    desc="Percentage of responses with a 5xx status (0 when there are none)"))
panels.append(stat(3, "Success Rate (2xx/3xx)", 12, 1, 6, 4,
    f'100 * (sum(rate({RESP[:-1]},status=~"[23].."}}[5m])) or vector(0)) / clamp_min(sum(rate({RESP}[5m])), 0.0001)',
    unit="percent", decimals=2, colorMode="background",
    thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 95}, {"color": "green", "value": 99}],
    desc="Percentage of responses with a 2xx/3xx status"))
panels.append(stat(4, "Uptime", 18, 1, 6, 4, f'time() - process_start_time_seconds{{{JOB}}}', unit="s",
    graphMode="none", desc="Time since the versus process started"))

# ---- HTTP Traffic ----
panels.append(row(101, "HTTP Traffic", 5))
panels.append(ts(5, "Request Rate by View", 0, 6, 12, 8,
    [expr(f'sum(rate({REQ}[5m])) by (view)', "{{view}}")], unit="reqps",
    desc="Requests/sec by Django view"))
panels.append(ts(6, "Responses by Status", 12, 6, 12, 8,
    [expr(f'sum(rate({RESP}[5m])) by (status)', "{{status}}")], unit="reqps", stack=True, fillOpacity=25,
    desc="Responses/sec by HTTP status code"))
panels.append({
    "id": 7, "type": "piechart", "title": "Requests by Method",
    "description": "Share of requests by HTTP method", "datasource": DS,
    "gridPos": {"x": 0, "y": 14, "w": 8, "h": 8},
    "fieldConfig": {"defaults": {"unit": "short", "color": {"mode": "palette-classic"}}, "overrides": []},
    "options": {"pieType": "donut", "legend": {"displayMode": "table", "placement": "right", "values": ["value", "percent"]},
        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "tooltip": {"mode": "single"}},
    "targets": [expr(f'sum(rate(django_http_requests_total_by_method_total{{{JOB}}}[5m])) by (method)', "{{method}}", instant=True)]})
panels.append(ts(8, "Response Body Size (rate)", 8, 14, 8, 8,
    [expr(f'sum(rate(django_http_responses_body_total_bytes_sum{{{JOB}}}[5m]))', "bytes/sec")], unit="Bps",
    desc="Response body bytes served per second"))
panels.append({
    "id": 9, "type": "table", "title": "Responses by View & Status",
    "description": "Cumulative responses since start", "datasource": DS,
    "gridPos": {"x": 16, "y": 14, "w": 8, "h": 8},
    "fieldConfig": {"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
    "options": {"showHeader": True, "sortBy": [{"displayName": "Value", "desc": True}]},
    "targets": [{"datasource": DS, "expr": f'sum(django_http_responses_total_by_status_view_method_total{{{JOB}}}) by (view, status)',
                 "format": "table", "instant": True, "refId": "A"}],
    "transformations": [{"id": "organize", "options": {"excludeByName": {"Time": True, "job": True}, "renameByName": {"Value": "Count"}}}]})

# ---- Latency (SLO-relevant) ----
panels.append(row(102, "Latency", 22))
panels.append(ts(10, "Request Latency Percentiles (overall)", 0, 23, 12, 8,
    [expr(f'histogram_quantile(0.99, sum by (le) (rate({LAT_ALL}{{{JOB}}}[5m])))', "p99"),
     expr(f'histogram_quantile(0.95, sum by (le) (rate({LAT_ALL}{{{JOB}}}[5m])))', "p95"),
     expr(f'histogram_quantile(0.50, sum by (le) (rate({LAT_ALL}{{{JOB}}}[5m])))', "p50")],
    unit="s", desc="Overall request latency (incl. middlewares)"))
panels.append(ts(11, "p99 Latency by View", 12, 23, 12, 8,
    [expr(f'histogram_quantile(0.99, sum by (le, view) (rate({LAT_VIEW}{{{JOB}}}[5m])))', "{{view}}")],
    unit="s", desc="p99 latency per Django view"))
panels.append(ts(12, "Categories Listing p99 (SLO: < 800ms)", 0, 31, 24, 7,
    [expr(f'histogram_quantile(0.99, sum by (le) (rate({LAT_VIEW}{{{JOB},view="categories-list"}}[5m])))', "categories-list p99")],
    unit="s", desc="The Versus SLO endpoint. Target p99 < 0.8s."))
panels[-1]["fieldConfig"]["defaults"]["thresholds"] = {"mode": "absolute", "steps": [
    {"color": "green", "value": None}, {"color": "red", "value": 0.8}]}
panels[-1]["fieldConfig"]["defaults"]["custom"]["thresholdsStyle"] = {"mode": "line"}

# ---- Runtime & Resources (Python / process) ----
panels.append(row(103, "Runtime & Resources", 38))
panels.append(ts(13, "CPU Usage (cores)", 0, 39, 12, 8,
    [expr(f'rate(process_cpu_seconds_total{{{JOB}}}[5m])', "cpu cores")], unit="short",
    desc="CPU cores consumed (1 = one full core)"))
panels.append(ts(14, "Memory", 12, 39, 12, 8,
    [expr(f'process_resident_memory_bytes{{{JOB}}}', "RSS (resident)"),
     expr(f'process_virtual_memory_bytes{{{JOB}}}', "virtual")], unit="bytes",
    desc="Process memory"))
panels.append(ts(15, "GC Collections & File Descriptors", 0, 47, 24, 7,
    [expr(f'sum(rate(python_gc_collections_total{{{JOB}}}[5m]))', "gc collections/sec"),
     expr(f'process_open_fds{{{JOB}}}', "open fds"),
     expr(f'process_max_fds{{{JOB}}}', "max fds")], unit="short",
    desc="Python GC activity and file-descriptor usage"))

dashboard = {
    "uid": "versus-app", "title": "Versus — Application Metrics",
    "tags": ["versus", "django", "application"], "timezone": "browser",
    "schemaVersion": 39, "version": 0, "refresh": "30s",
    "time": {"from": "now-1h", "to": "now"}, "editable": True, "graphTooltip": 1,
    "annotations": {"list": [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"},
                    "enable": True, "hide": True, "name": "Annotations & Alerts", "type": "dashboard"}]},
    "templating": {"list": []}, "panels": panels,
}

with open("/Users/elenafurtunapinar/Documents/312school/ubuntu-project/platform-tools-25c-ubuntu/eks-monitoring/grafana/dashboards/versus-app.json", "w") as f:
    json.dump(dashboard, f, indent=2)
print("panels:", len([p for p in panels if p["type"] != "row"]), "+ rows")
print("wrote versus-app.json")
