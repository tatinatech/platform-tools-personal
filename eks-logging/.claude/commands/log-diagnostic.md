Investigate log anomalies in the EFK stack. Arguments: `<service> [time-range] [namespace]`

Examples:
- `/log-diagnostic payments-api "last 30 minutes"`
- `/log-diagnostic auth-service "2026-06-09T14:00 to 2026-06-09T14:30" production`

---

Parse `$ARGUMENTS` to extract:
- **service** — first token (required)
- **time range** — quoted string or "last N minutes/hours" (default: `last 30 minutes`)
- **namespace** — last unquoted token if present (default: `logging`)

Then follow these steps in order. This is **read-only** — do not delete, restart, or patch any resource.

## Step 1 — Fetch logs from Elasticsearch

```bash
curl -s -u elastic:${ELASTIC_PASSWORD} \
  "http://elasticsearch.logging.svc.cluster.local:9200/kubernetes-logs-*/_search" \
  -H 'Content-Type: application/json' \
  -d '{
    "query": {
      "bool": {
        "must": [
          { "match": { "kubernetes.labels.app": "SERVICE_NAME" } },
          { "range": { "@timestamp": { "gte": "TIME_FROM", "lte": "TIME_TO" } } }
        ]
      }
    },
    "sort": [{ "@timestamp": { "order": "asc" } }],
    "size": 200
  }' | jq '.hits.hits[]._source | {time: ."@timestamp", level: .level, msg: .log}'
```

If Elasticsearch is unreachable, skip to step 2.

## Step 2 — Fetch live logs via kubectl

```bash
kubectl logs -n NAMESPACE deployment/SERVICE_NAME --since=30m --tail=500
kubectl logs -n NAMESPACE deployment/SERVICE_NAME --previous --tail=200
kubectl describe pod -n NAMESPACE -l app=SERVICE_NAME | grep -A 20 "Events:"
kubectl get events -n NAMESPACE --sort-by='.lastTimestamp' | grep SERVICE_NAME
```

## Step 3 — Check pod health

```bash
kubectl get pods -n NAMESPACE -l app=SERVICE_NAME -o wide
kubectl top pods -n NAMESPACE -l app=SERVICE_NAME
```

## Step 4 — If logs are missing, check Fluentd

```bash
kubectl get pods -n logging -l app=fluentd -o wide
kubectl logs -n logging daemonset/fluentd --tail=50 | grep -i error
```

## Step 5 — Output findings

After gathering evidence, produce this report:

```
## Log Diagnostic — SERVICE_NAME — TIME_RANGE

### Pod status
<output of kubectl get pods>

### Key log patterns
<3–5 most significant log lines or patterns, with timestamps>

### Events
<any Kubernetes events in the window>

### Hypothesis
<one paragraph: what likely caused the anomaly, based on the evidence>

### Recommended next steps (human action required)
<bullet list of actions an operator should take to confirm and fix>
```

Signals to watch for:

| Signal | Likely cause |
|---|---|
| `OOMKilled` | Memory limit too low, or memory leak |
| `CrashLoopBackOff` | Process exits non-zero — check last log lines |
| `Back-off restarting failed container` | Kubernetes throttling restarts |
| Repeated `ERROR`/`FATAL` with same message | Bad config, missing env var, dependency down |
| HTTP 5xx spike with no restart | Bad deploy, upstream dependency degraded |
| `connection refused` / `dial tcp` | Service dependency unreachable |
| No logs in range | Fluentd not on that node, or pod never scheduled |
