import json

DS = {"type": "prometheus", "uid": "PBFA97CFB590B2093"}
JOB = 'job="proshop"'
# The Overview tiles measure the real user-facing API surface (/api/*). The backend's
# bare GET / is NOT an API endpoint (the frontend is a separate app) and is hit by a
# stray health check that 500s — scoping service-health to /api/* keeps the at-a-glance
# view representative of the actual service. The diagnostic rows below stay unscoped so
# the / 500s remain visible on drill-down.
API = f'{JOB},route=~"/api/.*"'

def ts(id, title, x, y, w, h, targets, unit="short", desc="", legend="{{__field}}", stack=False, fillOpacity=10):
    # ensure each target in a panel has a unique refId (A, B, C, ...)
    for i, t in enumerate(targets):
        t["refId"] = chr(65 + i)
    return {
        "id": id, "type": "timeseries", "title": title, "description": desc,
        "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "custom": {
                    "drawStyle": "line", "lineInterpolation": "smooth", "lineWidth": 2,
                    "fillOpacity": fillOpacity, "showPoints": "never", "spanNulls": True,
                    "stacking": {"mode": "normal" if stack else "none", "group": "A"},
                },
                "color": {"mode": "palette-classic"},
            },
            "overrides": [],
        },
        "options": {
            "legend": {"displayMode": "table", "placement": "bottom",
                       "calcs": ["lastNotNull", "max", "mean"]},
            "tooltip": {"mode": "multi", "sort": "desc"},
        },
        "targets": targets,
    }

def expr(q, legend="", instant=False):
    return {"datasource": DS, "expr": q, "legendFormat": legend, "refId": "A", "instant": instant}

def multi(queries):
    out = []
    for i, (q, lf) in enumerate(queries):
        out.append({"datasource": DS, "expr": q, "legendFormat": lf,
                    "refId": chr(65 + i)})
    return out

def stat(id, title, x, y, w, h, q, unit="short", desc="", thresholds=None, colorMode="value", decimals=None, graphMode="area"):
    field = {"unit": unit, "color": {"mode": "thresholds"}}
    if decimals is not None:
        field["decimals"] = decimals
    if thresholds:
        field["thresholds"] = {"mode": "absolute", "steps": thresholds}
    else:
        field["thresholds"] = {"mode": "absolute", "steps": [{"color": "green", "value": None}]}
    return {
        "id": id, "type": "stat", "title": title, "description": desc,
        "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "fieldConfig": {"defaults": field, "overrides": []},
        "options": {
            "colorMode": colorMode, "graphMode": graphMode, "justifyMode": "auto",
            "textMode": "auto", "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
        },
        "targets": [expr(q, "", instant=True)],
    }

def row(id, title, y):
    return {"id": id, "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}

panels = []

# ---- Overview row ----
panels.append(row(100, "Overview", 0))
panels.append(stat(1, "API Request Rate", 0, 1, 6, 4,
    f'sum(rate(http_requests_total{{{API}}}[5m]))', unit="reqps", decimals=2,
    desc="HTTP requests per second across the API surface (/api/*)"))
panels.append(stat(2, "API Error Rate (5xx)", 6, 1, 6, 4,
    f'100 * (sum(rate(http_requests_total{{{API},status=~"5.."}}[5m])) or vector(0)) / clamp_min(sum(rate(http_requests_total{{{API}}}[5m])), 0.0001)',
    unit="percent", decimals=2, colorMode="background",
    thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 1}, {"color": "red", "value": 5}],
    desc="Percentage of API (/api/*) requests returning 5xx. Excludes the bare GET / route, which is not an API endpoint."))
panels.append(stat(3, "API Success Rate (2xx/3xx)", 12, 1, 6, 4,
    f'100 * sum(rate(http_requests_total{{{API},status=~"[23].."}}[5m])) / clamp_min(sum(rate(http_requests_total{{{API}}}[5m])), 0.0001)',
    unit="percent", decimals=2, colorMode="background",
    thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 95}, {"color": "green", "value": 99}],
    desc="Percentage of API (/api/*) requests returning 2xx/3xx"))
panels.append(stat(4, "Uptime", 18, 1, 6, 4,
    f'time() - process_start_time_seconds{{{JOB}}}', unit="s", graphMode="none",
    desc="Time since the proshop-backend process started"))

# ---- Traffic row ----
panels.append(row(101, "HTTP Traffic", 5))
panels.append(ts(5, "Request Rate by Status", 0, 6, 12, 8,
    [expr(f'sum(rate(http_requests_total{{{JOB}}}[5m])) by (status)', "{{status}}")],
    unit="reqps", stack=True, fillOpacity=25,
    desc="Requests/sec broken down by HTTP status code"))
panels.append(ts(6, "Request Rate by Route", 12, 6, 12, 8,
    [expr(f'sum(rate(http_requests_total{{{JOB}}}[5m])) by (route)', "{{route}}")],
    unit="reqps", desc="Requests/sec broken down by route"))

panels.append({
    "id": 7, "type": "piechart", "title": "Requests by Method",
    "description": "Share of total requests by HTTP method",
    "datasource": DS, "gridPos": {"x": 0, "y": 14, "w": 8, "h": 8},
    "fieldConfig": {"defaults": {"unit": "short", "color": {"mode": "palette-classic"}}, "overrides": []},
    "options": {"pieType": "donut", "legend": {"displayMode": "table", "placement": "right", "values": ["value", "percent"]},
                "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                "tooltip": {"mode": "single"}},
    "targets": [expr(f'sum(rate(http_requests_total{{{JOB}}}[5m])) by (method)', "{{method}}", instant=True)],
})
panels.append(ts(8, "5xx Error Rate by Route", 8, 14, 8, 8,
    [expr(f'sum(rate(http_requests_total{{{JOB},status=~"5.."}}[5m])) by (route)', "{{route}}")],
    unit="reqps", fillOpacity=20, stack=True, desc="5xx errors/sec by route"))
panels.append({
    "id": 9, "type": "table", "title": "Total Requests by Route & Status",
    "description": "Cumulative request counts since process start",
    "datasource": DS, "gridPos": {"x": 16, "y": 14, "w": 8, "h": 8},
    "fieldConfig": {"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
    "options": {"showHeader": True, "sortBy": [{"displayName": "Value", "desc": True}]},
    "targets": [{"datasource": DS, "expr": f'sum(http_requests_total{{{JOB}}}) by (route, status)',
                 "format": "table", "instant": True, "refId": "A"}],
    "transformations": [{"id": "organize", "options": {
        "excludeByName": {"Time": True, "job": True},
        "renameByName": {"Value": "Count"}}}],
})

# ---- Runtime / Resources row ----
panels.append(row(102, "Node.js Runtime & Resources", 22))
panels.append(ts(10, "CPU Usage (cores)", 0, 23, 12, 8,
    [expr(f'rate(process_cpu_seconds_total{{{JOB}}}[5m])', "total cpu"),
     expr(f'rate(process_cpu_user_seconds_total{{{JOB}}}[5m])', "user"),
     expr(f'rate(process_cpu_system_seconds_total{{{JOB}}}[5m])', "system")],
    unit="short", desc="CPU cores consumed (1 = one full core)"))
panels.append(ts(11, "Memory", 12, 23, 12, 8,
    [expr(f'process_resident_memory_bytes{{{JOB}}}', "RSS (resident)"),
     expr(f'nodejs_heap_size_used_bytes{{{JOB}}}', "heap used"),
     expr(f'nodejs_heap_size_total_bytes{{{JOB}}}', "heap total"),
     expr(f'nodejs_external_memory_bytes{{{JOB}}}', "external")],
    unit="bytes", desc="Process and V8 heap memory"))

panels.append(ts(12, "Event Loop Lag", 0, 31, 8, 8,
    [expr(f'nodejs_eventloop_lag_p99_seconds{{{JOB}}}', "p99"),
     expr(f'nodejs_eventloop_lag_p90_seconds{{{JOB}}}', "p90"),
     expr(f'nodejs_eventloop_lag_mean_seconds{{{JOB}}}', "mean")],
    unit="s", desc="Node.js event loop lag — high values mean the loop is blocked"))
panels.append(ts(13, "Active Handles & Requests", 8, 31, 8, 8,
    [expr(f'nodejs_active_handles_total{{{JOB}}}', "active handles"),
     expr(f'nodejs_active_requests_total{{{JOB}}}', "active requests")],
    unit="short", desc="Open libuv handles and in-flight async requests"))
panels.append(ts(14, "GC Time & File Descriptors", 16, 31, 8, 8,
    [expr(f'rate(nodejs_gc_duration_seconds_sum{{{JOB}}}[5m])', "gc time/sec"),
     expr(f'process_open_fds{{{JOB}}}', "open fds"),
     expr(f'process_max_fds{{{JOB}}}', "max fds")],
    unit="short", desc="Garbage-collection time per second and file descriptor usage"))

dashboard = {
    "uid": "proshop-app",
    "title": "ProShop — Application Metrics",
    "tags": ["proshop", "nodejs", "application"],
    "timezone": "browser",
    "schemaVersion": 39,
    "version": 0,
    "refresh": "30s",
    "time": {"from": "now-1h", "to": "now"},
    "editable": True,
    "graphTooltip": 1,
    "annotations": {"list": [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"},
                              "enable": True, "hide": True, "name": "Annotations & Alerts", "type": "dashboard"}]},
    "templating": {"list": []},
    "panels": panels,
}

with open("/Users/elenafurtunapinar/Documents/312school/ubuntu-project/platform-tools-25c-ubuntu/eks-monitoring/grafana/dashboards/proshop-app.json", "w") as f:
    json.dump(dashboard, f, indent=2)
print("panels:", len([p for p in panels if p['type'] != 'row']), "+ rows")
print("wrote proshop-app.json")
