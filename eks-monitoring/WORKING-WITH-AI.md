# Working with AI — MRP25CUBUN-6 Story 2.1 — Metrics & SLOs

*Author: Elena Furtuna Pinar. Story assigned: 2026-06-05. Story completed: [date]. Cluster / repo: [link to platform-tools-25c-ubuntu]*

---

## 1. My role vs. Claude's role

**I directed:**
- Which apps to write SLOs for (Proshop and Versus) and why — Claude presented the options and trade-offs, the decision was mine
- The SLO targets themselves (99.5% for Proshop orders, 99% p99 < 800ms for Versus) — Claude explicitly did not pick these for me
- The decision to defer Vera's weather app from the primary SLO because of external API dependency — my call after understanding the trade-off
- Catching that the branch name `feature/elena-eks-monitoring-slo-readme` didn't follow the team naming convention (`feature/STORY-X.X-description`) — I spotted this, Claude had not flagged it
- Deciding NOT to open a PR until the cluster is up and CI can actually pass — Claude suggested it, I made the judgment call

**Claude generated:**
- The full Helm chart scaffold (Chart.yaml, values.yaml, values-dev/staging/prod.yaml, all templates)
- The ServiceMonitor YAML for Proshop and Versus
- The PrometheusRule with SLO recording rules and burn-rate alerts
- The Grafana dashboards-as-code ConfigMap
- The README with SLO documentation and PromQL queries
- The exact instrumentation instructions sent to Diana (prom-client) and Nikita (django-prometheus)
- The deploy step wired into deploy-platform-tools.yaml — I typed it myself into VS Code after Claude explained every line

---

## 2. Decisions I made

**Decision 1 — Which app to anchor the primary SLO on**
Options: Proshop (POST /api/orders), Versus (GET /api/v1/categories/), Weather (GET /weather).
I chose Proshop as the primary SLO anchor because a failed order is the highest business-impact user journey — it's directly tied to revenue. Weather was excluded because its latency depends on external APIs outside the team's control, making the SLO hard to own and defend. Versus was kept as a secondary SLO.
Trade-off accepted: Proshop wasn't deployed yet on day one, so the SLO is initially measured against synthetic traffic.

**Decision 2 — 99.5% target for Proshop, not 99.9%**
Claude presented both options with the math. 99.9% gives ~43 minutes error budget per month — too tight for a student-operated cluster without a proper on-call rotation. 99.5% gives ~3.6 hours — realistic for the team while still being a meaningful commitment.
Trade-off accepted: lower target = less pressure, but also less impressive. Chose defensibility over appearance.

**Decision 3 — Scrape all three apps, not just one**
The ticket required "at least one" app. I decided to coordinate with all three teams (Diana, Nikita, Vera) on day one so instrumentation is in place when their apps deploy, rather than scrambling later.
Trade-off accepted: more cross-team coordination overhead upfront, but no last-minute blocking later.

**Decision 4 — Keep the PR in draft until CI can pass**
When the PR was showing a failed deployment check, Claude suggested converting to draft. I agreed — opening a PR that can't merge is noise for reviewers. Better to wait until the cluster is up and the workflow actually runs.

**Decision 5 — Not committing a hard-coded IP for the long term**
After adding my home IP to values-dev.yaml, I raised the question of dynamic IPs. Claude hadn't flagged this. We documented it in the values file with a comment explaining the limitation. For the demo this is fine; for a real team this would need a VPN or fixed exit IP.

**Decision 6 — Writing my own Prometheus and Grafana templates instead of vendoring upstream charts**
After my PM reviewed the work, he pointed out that depending on kube-prometheus-stack
(for Prometheus) and the grafana/grafana chart meant I was deploying — and would have
to defend in an interview — templates I hadn't written and couldn't fully explain. He
asked me to write my own raw Kubernetes manifests for Prometheus and Grafana, while
keeping the Helm dependency for Alertmanager (acceptable because it's a smaller, well-bounded chart).

I made the call to do the full rewrite: Prometheus became a hand-written StatefulSet +
ConfigMap (prometheus.yml) + headless Service + ClusterRole/ClusterRoleBinding +
ServiceAccount; Grafana became a Deployment + ConfigMap (datasources + grafana.ini) +
Service + ServiceAccount. Alertmanager kept its vendored dependency.

Why this was the right call beyond "PM said so": going raw forced me to understand what
the Operator was doing for me. The migration surfaced three things I'd been getting for
free and now own explicitly — ServiceMonitors became kubernetes_sd_config scrape jobs in
my own prometheus.yml, the PrometheusRule became a native rules file referenced via
rule_files, and the AlertmanagerConfig CRD became native alertmanager.yml config. I can
now explain Prometheus service discovery, RBAC for cross-namespace scraping, and rule
evaluation at the config level rather than pointing at a CRD and saying "the Operator
handles it."

Trade-off accepted: more code I own and maintain, and I lose the Operator's conveniences
(dynamic ServiceMonitor discovery, automatic rule reloading). For a learning project where
the graded skill is understanding, that trade-off is correct. For a large production fleet,
the Operator's automation would likely win — and being able to articulate *that* trade-off
is itself the point.

---

## 3. What Claude got wrong

*[Fill in with specifics as the project progresses — include commit SHAs, error messages, PR comments as evidence]*

**Incident 1 — Branch naming convention not flagged**
Claude created the initial branch as `feature/elena-eks-monitoring-slo-readme`. The team convention (visible in other repos) is `feature/STORY-X.X-short-description`. Claude did not check the existing branches before naming ours. I caught it by asking Claude to check the other repos. Had to rename the branch, re-push, delete the old branch, and the original PR was closed as a result.
Evidence: git history shows branch rename commit on 2026-06-05.

**Incident 2 — Dynamic IP problem not raised proactively**
Claude suggested adding a home public IP to `values-dev.yaml` without mentioning that home IPs are typically dynamic (change on router restart) and location-dependent (different IP at coffee shop vs. home). I raised this myself. Claude then explained VPN, CIDR range, and AWS security group approaches — but should have flagged this upfront.

**Incident 3 — Team domain placeholder unverified**
Claude used `312ubuntu.com` as the Grafana hostname domain without confirming this is the actual team domain. This is a placeholder that needs to be verified with the PM. All ingress hostnames in values-dev/staging/prod.yaml may need updating.
*[Update this once confirmed in PM meeting]*

**Incident 4 — ServiceMonitor release label not included**
Claude wrote the ServiceMonitor without the `release: monitoring` label. 
Prometheus Operator is configured with `serviceMonitorSelector: matchLabels: release: monitoring` 
— any ServiceMonitor without this label is silently ignored. Claude did not check the 
Prometheus selector configuration before writing the ServiceMonitor. Caught during debugging 
when the target wasn't appearing.

**Incident 5 — Port named "http" instead of "metrics"**
Claude assumed Diana's Service port would be named "http". It had no name at all, 
and the correct name to use was "metrics" to match the /metrics endpoint convention. 
Required patching both the Service (to add the name) and the ServiceMonitor (to use 
the correct name).

**Incident 6 — RBAC not considered for cross-namespace scraping**
Claude did not mention that Prometheus needs a RoleBinding in each target namespace 
to discover Services. The proshop namespace had no RoleBinding so Prometheus couldn't 
see the Service at all. Fixed by creating a RoleBinding manually — this should be 
added to the Helm chart as a template.

**Incident 7 — Wrong label name in SLO queries: status_code vs status**
Claude wrote SLO PromQL queries using `status_code` as the label name. Diana's 
prom-client implementation uses `status` instead. Claude did not check the actual 
metric labels before writing the queries — discovered by querying Prometheus directly 
and reading the real label names. All four SLO recording rules had to be updated.

**Incident 8 — method label assumed but not present**
Claude wrote SLO queries filtering by `method="POST"` for the orders endpoint. 
Diana's prom-client setup does not emit a method label at all. Claude assumed a 
standard prom-client setup without verifying what labels Diana actually exposed. 
Removed the method filter from all four recording rules.

**Incident 9 — Cluster name not updated in all files**
When switching from the temporary cluster (`eks-dev`) to the permanent cluster 
(`ubuntu-dev-cluster`), Claude missed that the cluster name existed in multiple 
files: the workflow, values-dev.yaml, values-staging.yaml, values-prod.yaml, and 
values.yaml. Had to grep across the repo to find all occurrences and fix them 
one by one.

**Incident 10 — IPv6 cluster: Alertmanager gossip mesh crash**
Claude did not anticipate that Alertmanager's gossip clustering (memberlist) 
requires a private IPv4 address to advertise. The new permanent cluster 
(`ubuntu-dev-cluster`) is IPv6-only — Alertmanager crashed immediately with 
"no private IP found." Fix: add `extraArgs: cluster.listen-address: ""` to 
disable clustering. Claude should have flagged this as a known IPv6 gotcha 
before deploying.

**Incident 11 — StorageClass not set as default on new cluster**
Alertmanager PVC could not bind because gp2 StorageClass was not set as the 
default on the new cluster. Claude did not check StorageClass availability 
before deploying a chart with persistence enabled. Fix: 
`kubectl patch storageclass gp2 -p '{"metadata": {"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'`

**Incident 12 — Gateway API CRDs not installed**
Claude replaced the Grafana ingress-nginx Ingress with a Gateway API HTTPRoute 
(following Story 1.3's conventions) without first verifying that the Gateway API 
CRDs were installed on the cluster. Helm failed with "no matches for kind HTTPRoute." 
Gateway API deployment is blocked on Andrii S. deploying his gateway setup to 
ubuntu-dev-cluster first.

**Incident 13 — ServiceMonitor/PrometheusRule CRDs left in chart after removing the Operator**
After migrating Prometheus off the kube-prometheus-stack dependency to raw
self-managed templates, the chart still contained ServiceMonitor and
PrometheusRule resources (kind: monitoring.coreos.com/v1). Those CRDs only
exist when the Prometheus Operator is installed — which I had just removed.
Helm failed: "no matches for kind ServiceMonitor / PrometheusRule." Claude did
not flag that going raw means those Operator CRDs stop working. Fix: migrated
the scrape targets into the prometheus.yml ConfigMap as kubernetes_sd_config
jobs, and the SLO rules into a rules ConfigMap + rule_files. This is the
correct native-Prometheus pattern and a good thing to be able to explain.

**Incident 14 — Proshop success-rate recording rule always returned 1.0**
While migrating the SLO rules, found the Proshop success-rate recording rules
had identical numerator and denominator (both unfiltered http_requests_total),
so the ratio was always 1.0 — the SLO would never show a breach. The numerator
needed status=~"2.." to count only successful requests. This bug had been
sitting in the rules since they were first written. Fixed in both rate5m and
rate30d rules.

**Incident 15 — AlertmanagerConfig CRD also broke after removing the Operator**
Same root cause as Incident 13, for Alertmanager: my chart had a config using
kind: AlertmanagerConfig (monitoring.coreos.com/v1alpha1), another Operator
CRD. CI failed the same way. Fix: converted to native alertmanager.yml config
in the dependency chart's values (snake_case: group_by, group_wait, etc.),
preserving the Story 2.3 seam in native format.

**Incident 16 — Namespace ownership conflict between manual create and Helm**
Creating the monitoring namespace manually with `kubectl create namespace`,
then deploying a chart that also templated the namespace, caused Helm to refuse:
"namespace exists and cannot be imported... missing app.kubernetes.io/managed-by."
Three things were trying to own the namespace (manual kubectl, the chart's
namespace template, and --create-namespace). Resolved by removing the namespace
template and letting --create-namespace own it.

**Incident 17 — Prometheus StatefulSet CrashLoop on volume permissions**
Raw Prometheus crashed immediately: "open /prometheus/queries.active: permission
denied." The prometheus container runs as a non-root user (65534) but the
mounted PVC was root-owned. Claude's initial StatefulSet had no securityContext.
Fix: added securityContext fsGroup/runAsUser 65534 so the volume is writable.

**Incident 18 — "restricted to my house IP" was not actually true**
I believed Grafana was reachable only from my home IP (it had been, via the old
ingress-nginx `whitelist-source-range` annotation). When I asked Claude to codify
the allowlist, it checked the live ALB and found the shared `team-gateway` security
group allowed `0.0.0.0/0` + `::/0` on 80/443 with **no WAF** — Grafana (and every
other team's app on that ALB) was open to the internet, protected only by the login
form. The IP restriction had been silently dropped in the migration from
ingress-nginx to the shared Gateway API ALB and never replaced. Lesson: verify a
control is still in force after a migration — don't assume it carried over.

**Incident 19 — Claude's WAF rule matched nothing (base64 SearchString)**
Claude wrote the WAFv2 host-match rule passing the hostname as a plain string in the
`--rules` JSON. A `ByteMatchStatement.SearchString` nested in JSON is a **blob** the
CLI base64-*decodes*, so `grafana-ubuntu-dev.312ubuntu.com` silently became
`grafanaubuntudev312ubuntucom` (every `.` and `-` dropped) and would never match.
Caught because we deployed in **Count** mode first and verified the stored value
decodes back to the real host before trusting it. Fix: base64-encode the host in the
rule. The Count-first rollout — prove the rule with CloudWatch match metrics, then
switch to Block — also avoids locking myself out.

**Incident 20 — both SLOs were querying labels the apps don't emit**
Making the SLOs actually track surfaced two label mismatches, both found by querying
live Prometheus rather than trusting the rules:
- *Versus:* the latency rule filtered `view="CategoryListViewSet"`, but django-prometheus
  labels the view `categories-list`. One-line fix in the rules ConfigMap → the SLO now
  tracks (p99 ≈ 1.8s, breaching the 800ms target, which is honest).
- *Proshop:* subtler. `/api/orders` exists (auth-protected), so I built an authenticated
  order generator (login → fetch product → POST order) that creates real 201s. But the
  SLO still showed nothing: Proshop's prom-client labels `route` **router-relative**, so
  every successful order (170+) was recorded as `route="/"`, not `route="/api/orders"`
  (which only held the failed/pre-auth attempts). I traced it to her branch
  `feature/3.3-ubuntu-proshop-k8s`, `backend/server.js`: the tracking middleware reads
  `route: req.path` *inside* `res.on('finish')`, and Express has rewritten `req.path` to the
  router-relative `/` by the time `finish` fires for async sub-router routes. Fix sent:
  snapshot `req.originalUrl.split('?')[0]` at middleware entry (originalUrl is never mutated).
  Decision (mine): keep the faithful order-success SLO definition, file the bug with Diana,
  and leave the order-gen running so the gauge lights up the moment she fixes it — rather
  than re-anchor the SLO to a vaguer "overall availability" just to make a number move.

Lesson reinforced: a recording rule that returns "no data" is usually a label assumption,
not a Prometheus problem — verify against the real series before trusting the query.
*[Add more incidents here as the project progresses]*

---

## 4. What I verified, and how

**Verified on day one (before cluster):**
- Read every line of the deploy step in deploy-platform-tools.yaml myself before committing — understood what each command does and why
- Checked Diana's and Nikita's repos directly to confirm neither had added instrumentation yet — rather than assuming they had acted on my message
- Ran `git diff` before committing the workflow change to confirm only the expected lines were added
- Ran `git status` at each step of the commit/push flow rather than trusting the previous step worked

**Verified on permanent cluster (2026-06-15):**
- [x] All three components (prometheus-0, alertmanager-0, grafana) Running on ubuntu-dev-cluster, deployed via the deploy-platform-tools.yaml workflow (not manual helm)
- [x] Grafana login confirmed working with admin credentials
- [x] Both Prometheus and CloudWatch datasources present in Grafana (Connections → Data sources)
- [x] HTTPRoute confirmed Accepted: True, ResolvedRefs: True against team-gateway
- [x] Diagnosed the ALB controller IAM blocker myself — read the gateway events, found AccessDenied on elasticloadbalancing:SetRulePriorities, traced it to the alb-controller-irsa role missing rule-management actions. Reported with exact root cause; Hanna patched the policy (v2).
- [x] After the IAM fix, verified the gateway reconciled (SuccessfullyReconciled, Programmed: True) and that Grafana answers through the ALB: curl with Host header returned HTTP 200 with Grafana's security headers (X-Frame-Options: deny), proving the full Gateway API path carries traffic — not the ALB's own 404.

**Still to verify:**
- [ ] Query Prometheus directly to confirm scrape targets show as UP (once apps are deployed)
- [ ] SLO gauge panel shows a number against traffic (synthetic is fine)
- [ ] Grafana reachable at grafana-ubuntu-dev.312ubuntu.com once DNS is created
- [ ] Dashboards confirmed loaded from ConfigMap, not hand-clicked
- [ ] Access blocked from a non-allowlisted IP once the IP filter is added
- [ ] HTTPS works once Sergii's 443 listener + cert lands (Story 1.5, ETA Monday)
---

## 5. What I'd do differently next time

*[Fill in honestly at the end of the project]*

**Notes so far (day one):**
- Check existing branch names in all repos before creating a new branch — took 2 minutes to fix but caused a PR to be closed unnecessarily
- Verify placeholders (domain names, IPs, namespace names) with the PM before writing them into config files — easier to confirm upfront than to find and replace later
- Ask cross-team dependencies (Diana, Nikita, Vera) for confirmation that they've actually done the instrumentation, not just that they've read the message

*[Add more reflections as the project progresses]*

---

## How to use this document before an interview

Pick one incident from §3 or §4 and rehearse it in STAR format — Situation, Task, Action, Result. ~90 seconds out loud.

Example using Incident 1:
- **Situation:** Working on a team project with branch protection rules and PR review requirements
- **Task:** Get my monitoring stack code into the repo following team conventions
- **Action:** Noticed the branch name didn't match the convention used in other repos, renamed it, re-pushed, and closed the incorrect PR before anyone reviewed it
- **Result:** Branch correctly named, no confusion for reviewers, learned to check team conventions before creating branches

---

*Last updated: 2026-06-15. Continue updating as the project progresses.*
