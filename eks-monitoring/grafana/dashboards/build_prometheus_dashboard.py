import json

# Slim Prometheus self-monitoring dashboard — "is the monitoring itself healthy?"
# Requires the `prometheus` self-scrape job (added to prometheus.yml).
DS = {"type": "prometheus", "uid": "PBFA97CFB590B2093"}
PVC_BYTES = 10 * 1024 * 1024 * 1024   # 10Gi PVC (prometheus storage.size)

def ts(id, title, x, y, w, h, targets, unit="short", desc="", legend_thresh=None):
    for i, t in enumerate(targets):
        t["refId"] = chr(65 + i)
    defaults = {"unit": unit, "custom": {
        "drawStyle": "line", "lineInterpolation": "smooth", "lineWidth": 2,
        "fillOpacity": 10, "showPoints": "never", "spanNulls": True,
        "stacking": {"mode": "none", "group": "A"}}, "color": {"mode": "palette-classic"}}
    if legend_thresh is not None:
        defaults["thresholds"] = {"mode": "absolute", "steps": [
            {"color": "green", "value": None}, {"color": "red", "value": legend_thresh}]}
        defaults["custom"]["thresholdsStyle"] = {"mode": "line"}
    return {"id": id, "type": "timeseries", "title": title, "description": desc, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {"legend": {"displayMode": "table", "placement": "bottom",
                    "calcs": ["lastNotNull", "max", "mean"]}, "tooltip": {"mode": "multi", "sort": "desc"}},
        "targets": targets}

def expr(q, legend="", instant=False):
    return {"datasource": DS, "expr": q, "legendFormat": legend, "refId": "A", "instant": instant}

def stat(id, title, x, y, w, h, q, unit="short", desc="", thresholds=None, colorMode="value", decimals=None, gauge=False, mn=None, mx=None):
    field = {"unit": unit, "color": {"mode": "thresholds"}}
    if decimals is not None: field["decimals"] = decimals
    if mn is not None: field["min"] = mn
    if mx is not None: field["max"] = mx
    field["thresholds"] = {"mode": "absolute", "steps": thresholds or [{"color": "green", "value": None}]}
    return {"id": id, "type": "gauge" if gauge else "stat", "title": title, "description": desc, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "fieldConfig": {"defaults": field, "overrides": []},
        "options": ({"showThresholdLabels": False, "showThresholdMarkers": True} if gauge else
                    {"colorMode": colorMode, "graphMode": "area", "justifyMode": "auto", "textMode": "auto"}) |
                   {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}},
        "targets": [expr(q, "", instant=True)]}

panels = []
# ---- at-a-glance stat strip ----
panels.append(stat(1, "Targets Up", 0, 0, 6, 4, 'sum(up)', desc="Scrape targets currently up"))
panels.append(stat(2, "Targets Down", 6, 0, 6, 4, 'count(up == 0) or vector(0)', colorMode="background",
    thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 1}],
    desc="Targets failing to scrape — investigate before trusting other dashboards"))
panels.append(stat(3, "TSDB Disk Used (% of 10Gi PVC)", 12, 0, 6, 4,
    f'100 * (prometheus_tsdb_storage_blocks_bytes + prometheus_tsdb_wal_storage_size_bytes) / {PVC_BYTES}',
    unit="percent", decimals=1, gauge=True, mn=0, mx=100,
    thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 70}, {"color": "red", "value": 90}],
    desc="TSDB on-disk (blocks + WAL) vs the 10Gi PVC. Full = Prometheus crashes."))
panels.append(stat(4, "Rule Eval Failures (5m)", 18, 0, 6, 4,
    'sum(increase(prometheus_rule_evaluation_failures_total[5m])) or vector(0)', colorMode="background",
    thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 1}],
    desc="Recording/alerting rule evaluation failures — stale SLOs if > 0"))

# ---- the four trend panels ----
panels.append(ts(5, "Targets Up by Job", 0, 4, 12, 8,
    [expr('sum by (job) (up)', "{{job}}")], desc="Per-job scrape target count (drops = scrape breakage)"))
panels.append(ts(6, "TSDB On-Disk (blocks + WAL)", 12, 4, 12, 8,
    [expr('prometheus_tsdb_storage_blocks_bytes', "persisted blocks"),
     expr('prometheus_tsdb_wal_storage_size_bytes', "WAL")],
    unit="bytes", desc=f"On-disk TSDB usage. PVC ceiling = 10Gi ({PVC_BYTES} bytes)."))
panels.append(ts(7, "Scrape Duration (max by job)", 0, 12, 12, 8,
    [expr('max by (job) (scrape_duration_seconds)', "{{job}}")], unit="s",
    desc="Slow scrapes risk timing out (default scrape_timeout)"))
panels.append(ts(8, "Rule Group Eval Duration", 12, 12, 12, 8,
    [expr('prometheus_rule_group_last_duration_seconds', "{{rule_group}}")], unit="s",
    desc="Per-group rule evaluation time (must stay under the 30s interval)"))

dashboard = {
    "uid": "prometheus-self", "title": "Prometheus — Self Monitoring",
    "tags": ["prometheus", "monitoring", "ubuntu"], "timezone": "browser",
    "schemaVersion": 39, "version": 0, "refresh": "30s",
    "time": {"from": "now-3h", "to": "now"}, "editable": True, "graphTooltip": 1,
    "annotations": {"list": [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"},
                    "enable": True, "hide": True, "name": "Annotations & Alerts", "type": "dashboard"}]},
    "templating": {"list": []}, "panels": panels,
}
with open("/Users/elenafurtunapinar/Documents/312school/ubuntu-project/platform-tools-25c-ubuntu/eks-monitoring/grafana/dashboards/prometheus-self.json", "w") as f:
    json.dump(dashboard, f, indent=2)
print("panels:", len(panels))
print("wrote prometheus-self.json")
