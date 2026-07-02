# SLO synthetic traffic

Generators that drive the two SLOs so their dashboards track. These are **manual
utilities**, not part of the Helm charts or the CI deploy — apply/remove by hand.

| File | Feeds SLO | What it does |
|---|---|---|
| `proshop-order-gen.yaml` | `slo:proshop_order_success_rate:*` | Logs in (seeded `admin@email.com`), fetches a product, `POST /api/orders` on a loop → real 2xx orders. ConfigMap (stdlib-Python script) + Deployment in ns `proshop`. |
| `versus-load-gen.yaml` | `slo:versus_categories_*` | `GET /api/v1/categories/` on a loop → populates the `categories-list` Django latency histogram. Deployment in ns `versus`. |

```bash
kubectl apply -f eks-monitoring/slo-traffic/proshop-order-gen.yaml
kubectl apply -f eks-monitoring/slo-traffic/versus-load-gen.yaml
# remove when no longer needed:
kubectl delete -f eks-monitoring/slo-traffic/proshop-order-gen.yaml -f eks-monitoring/slo-traffic/versus-load-gen.yaml
```

Notes:
- **Why Proshop needs auth:** `POST /api/orders` requires a JWT cookie; unauthenticated
  probes only produce 401s (no 2xx for the SLO to measure). The generator runs the real
  authenticated journey. The cookie is `Secure`; over in-cluster http the generator clears
  that flag so it is sent (acceptable for synthetic load only).
- **Why Versus needed a rule fix too:** the recording rule originally filtered
  `view="CategoryListViewSet"`, but `django-prometheus` labels the view `categories-list`.
  Fixed in `prometheus/templates/prometheus-rules-configmap.yaml`; the load-gen keeps the
  histogram fed with fresh samples.
