# Datadog to Self-Hosted LGTM Migration Notes

## 1. Dual-Shipping Validation Strategy (Zero Blind-Spot Cutover)

Before retiring Datadog agents and billing seats, run a 14-day parallel dual-ship phase:

1. **Metrics:** Configure OpenTelemetry Collector (`prometheusremotewrite`) or Prometheus `remote_write` to fan out identical scrape targets to both Datadog and Mimir (`http://mimir-gateway.observability.svc.cluster.local/api/v1/push`). Validate cardinality, scrape interval parity, and alert evaluation timing on key SLOs (`CIRunnerQueueWaitHigh`, API p99 latency, 5xx rates) side by side.
2. **Logs:** Run Fluent Bit / Vector DaemonSets with two outputs: existing Datadog log intake and Loki gateway (`http://loki-gateway.observability.svc.cluster.local/loki/api/v1/push`). Compare daily ingested GB and verify structured JSON label extraction (`namespace`, `app`, `trace_id`) resolves cleanly in Grafana Explore.
3. **Traces:** Point OTLP gRPC/HTTP collectors (`4317`/`4318`) at Tempo (`tempo-distributor`) while mirroring sampled traces to Datadog APM. Verify `tracesToLogsV2` and Tempo `metricsGenerator` span metrics match Datadog service-map counts within 2% before disabling Datadog APM.
4. **Shadow Alerting:** Keep PagerDuty/Slack routing pointed at Datadog during Week 1 while Grafana unified alerting routes to a shadow `#obs-migration-shadow` channel. Promote Grafana alerts to primary paging only after zero missed or spurious triggers over 7 consecutive days.

## 2. S3 Retention Sizing and FinOps Math

Separating compute from S3 object storage (`terraform/s3_and_irsa.tf`) eliminates per-host SaaS licensing and local EBS volume inflation:

| Signal | Bucket | Retention | Typical Daily Ingest (80 Devs) | Steady-State S3 Footprint (Compressed) | Monthly S3 + Request Cost Estimate |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Logs (Loki) | `*-obs-loki` | 30 days | ~35 GB raw -> ~6 GB Snappy/zstd chunks | ~180 GB | ~$4.20 storage + ~$3 PUT/GET |
| Traces (Tempo) | `*-obs-tempo` | 14 days | ~25 GB spans -> ~5 GB Parquet blocks | ~70 GB | ~$1.60 storage + ~$2 PUT/GET |
| Metrics (Mimir) | `*-obs-mimir` | 90 days | ~180k active series (~12 GB/mo TSDB blocks) | ~36 GB | ~$0.85 storage + ~$4 PUT/GET |

* **Compute footprint on Graviton ARM64:** Running Loki (`SimpleScalable`), Mimir, Tempo, and Grafana on `m7g`/`c7g` nodes keeps total EKS telemetry compute around 10-14 vCPU (~$180-$250/month on Savings Plans / On Demand), compared to typical Datadog APM + Logs + Custom Metrics spend of $2,500-$4,000/month at the same team scale.
* **Multipart cleanup:** Every S3 lifecycle policy includes `abort_incomplete_multipart_upload` at `7` days so aborted compactor or ingester uploads never accrue silent storage charges.

## 3. Cardinality Guardrails in Mimir

Unbounded labels (request IDs, git commit SHAs, pod UIDs) can exhaust ingester memory and trigger OOM kills if left unguarded:

* **Collector-side relabeling:** Drop high-cardinality labels (`pod_template_hash`, raw URL query strings, user IDs) at scrape/OTel Collector `metric_relabel_configs` before `remote_write`.
* **Per-tenant Mimir limits:** Enforce `max_global_series_per_user`, `max_global_series_per_metric`, and `max_label_names_per_series: 30` inside `mimir.structuredConfig.limits` so a misbehaving exporter is rate-limited instead of degrading cluster-wide ingestion.
* **ARC listener hygiene:** Scrape only the `gha-runner-scale-set` listener `/metrics` endpoint (`gha_job_startup_duration_seconds_bucket`, `gha_assigned_jobs`, `gha_running_jobs`, `gha_registered_runners`, `gha_desired_runners`) and avoid exporting per-job ephemeral labels into Mimir.

## 4. Cutover Checklist and Instant Rollback Plan

1. **Cutover gates:**
   * 7 days of shadow-alert parity between Datadog monitors and Grafana unified alerting.
   * Verified S3 lifecycle expiration and Pod Identity IAM boundaries (`loki`, `mimir`, and `tempo` roles isolated to their own buckets).
   * Verified `helm template` and `scripts/validate.py` passing in CI.
2. **Rollback procedure (under 5 minutes):**
   * Re-enable the Datadog Cluster Agent / Node Agent Helm release (`helmfile -e prod -l app=datadog sync`) or revert the OTel Collector / Fluent Bit pipeline ConfigMap commit in ArgoCD to restore Datadog forwarding immediately.
   * Keep Mimir/Loki/Tempo S3 buckets intact during the 30-day post-cutover soak window before decommissioning SaaS API keys.
