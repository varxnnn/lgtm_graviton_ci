# Self-Hosted LGTM Observability and AWS Graviton CI Platform

[![CI](https://github.com/varxnnn/lgtm_graviton_ci/actions/workflows/ci.yml/badge.svg)](https://github.com/varxnnn/lgtm_graviton_ci/actions/workflows/ci.yml)

A sanitized reference blueprint replacing SaaS observability (Datadog) and hosted CI runners with a self-hosted Grafana LGTM stack (Loki, Grafana, Tempo, Mimir) backed by Amazon S3 plus Actions Runner Controller (`gha-runner-scale-set`) running on AWS Graviton ARM64 Spot nodes with scheduled peak-hour prescaling and queue-wait alerting.

All bucket names, account IDs (`123456789012`), organization names (`example-org`), and endpoints use RFC 2606 documentation placeholders.

## Impact Context

Across a regulated engineering organization serving 80 developers:

* **Observability:** Migrated production telemetry from Datadog to individual S3-backed Helm releases for Loki, Tempo, Mimir, and Grafana via Helmfile and ArgoCD, decoupling long-term retention cost from compute.
* **CI Compute:** Cut CI expenditure by 45% by moving workflows to self-hosted Graviton ARM64 runners using `gha-runner-scale-set`, with a lightweight Kubernetes CronJob patching `minRunners` up during peak workday hours and back down off-peak.
* **Reliability Signal:** Alerted directly on job queue wait time (`gha_job_startup_duration_seconds_bucket`) and pending runner backlog in Grafana so build queue latency stays visible before impacting developers.

## Architecture Overview

```mermaid
flowchart TB
    subgraph CI["CI Runner Fleet (arc-runners)"]
        GH["GitHub Organization Workflows"] --> ARC["gha-runner-scale-set-controller"]
        ARC --> Runners["Graviton ARM64 Spot Runner Pods"]
        CronUp["CronJob: peak-prescale-up (minRunners: 8)"] -->|"PATCH autoscalingrunnersets"| ARC
        CronDn["CronJob: offpeak-scale-down (minRunners: 1)"] -->|"PATCH autoscalingrunnersets"| ARC
    end

    subgraph LGTM["Self-Hosted LGTM Stack (observability)"]
        Mimir["Mimir (Metrics)"]
        Loki["Loki (Logs)"]
        Tempo["Tempo (Traces)"]
        Grafana["Grafana (Dashboards & Alerts)"]
    end

    subgraph Storage["Amazon S3 Object Storage (Pod Identity + KMS)"]
        S3M["S3: Mimir Blocks & Ruler (90d)"]
        S3L["S3: Loki Chunks & Index (30d)"]
        S3T["S3: Tempo Trace Blocks (14d)"]
    end

    Runners -->|"Listener /metrics scrape"| Mimir
    Mimir --> S3M
    Loki --> S3L
    Tempo --> S3T
    Grafana --> Mimir
    Grafana --> Loki
    Grafana --> Tempo
    Grafana --> Alert["Queue Wait & Pending Job Alerts"]
```

## Key Design Decisions

| Component | Design Choice | Production Tradeoff |
| :--- | :--- | :--- |
| LGTM Deployment | Separate Helm charts via Helmfile and ArgoCD | Clean per-component upgrade blast radius instead of monolithic umbrella upgrades |
| Storage Backend | Amazon S3 with KMS CMK, TLS-only policy, and Pod Identity | Eliminates high local EBS storage bills, enforces per-component IAM boundaries, and survives pod replacement cleanly |
| CI Scaling | `gha-runner-scale-set` on Graviton Spot + CronJob patch | Keeps runner pods fast on ARM64 while eliminating cold-boot wait at morning peak |
| Karpenter Rule for CI | `consolidationPolicy: WhenEmpty` on `ci-graviton-spot` pool | Prevents Karpenter from evicting a busy runner mid-build |
| Primary CI Alerts | Job queue wait time and pending job backlog | Measures actual developer wait latency rather than noisy node CPU percentages |

## Migration Strategy

See [docs/datadog_to_lgtm_migration_notes.md](docs/datadog_to_lgtm_migration_notes.md) for the dual-shipping validation strategy, S3 retention sizing and FinOps math, Mimir cardinality guardrails, and instant rollback checklist.

## Notes on ARC Metric Names

Listener metric names can vary slightly between minor releases of `gha-runner-scale-set`. Before enabling alerts in a live cluster, port-forward the listener metrics port and confirm exact names (`gha_job_startup_duration_seconds_bucket`, `gha_assigned_jobs`, `gha_running_jobs`, `gha_registered_runners`, `gha_desired_runners`, `gha_completed_jobs_total`).

## Local Verification

Commands executed and verified in this repository:

```powershell
# Terraform formatting, initialization, and validation
terraform -chdir=terraform fmt -check -recursive
terraform -chdir=terraform init -backend=false
terraform -chdir=terraform validate

# YAML, dashboard JSON, and cross-file consistency checks
python scripts/validate.py
python -c "import pathlib, yaml; [list(yaml.safe_load_all(p.open(encoding='utf-8'))) for p in pathlib.Path('.').rglob('*.y*ml')]"

# Helm template rendering with pinned chart versions and values
helm template grafana grafana/grafana --version 8.8.2 -n observability -f values/grafana.yaml -f alerts/ci_runner_alerts.yaml
helm template loki grafana/loki --version 6.24.0 -n observability -f values/loki.yaml
helm template mimir grafana/mimir-distributed --version 5.5.1 -n observability -f values/mimir.yaml
helm template tempo grafana/tempo-distributed --version 1.29.0 -n observability -f values/tempo.yaml
helm template arc-controller oci://ghcr.io/actions/actions-runner-controller-charts/gha-runner-scale-set-controller --version 0.10.1 -n arc-systems -f values/arc_controller.yaml
helm template graviton-runners oci://ghcr.io/actions/actions-runner-controller-charts/gha-runner-scale-set --version 0.10.1 -n arc-runners -f values/arc_scale_set_graviton.yaml

# Trivy infrastructure and Kubernetes manifest security scan
trivy config --exit-code 1 --severity HIGH,CRITICAL .
```

## Quick Start

1. Copy `terraform/terraform.tfvars.example` to `terraform/terraform.tfvars` and set your cluster name and bucket prefix.
2. Provision S3 buckets, KMS key, lifecycle policies, and Pod Identity roles:
   `terraform -chdir=terraform init && terraform -chdir=terraform plan`
3. Apply the dedicated CI Spot `NodePool`:
   `kubectl apply -f karpenter/ci_graviton_nodepool.yaml`
4. Install LGTM and ARC releases via Helmfile:
   `helmfile -f helmfile/helmfile.yaml.gotmpl apply`
5. Apply peak-hour prescaler RBAC and CronJobs:
   `kubectl apply -f arc/prescaler_rbac.yaml -f arc/prescaler_cronjobs.yaml`
6. Import `dashboards/ci_runners_overview.json` into Grafana.

## Repository Structure

```text
.
├── .gitattributes
├── .github/
│   └── workflows/
│       └── ci.yml
├── .gitignore
├── LICENSE
├── README.md
├── alerts/
│   └── ci_runner_alerts.yaml
├── arc/
│   ├── prescaler_cronjobs.yaml
│   └── prescaler_rbac.yaml
├── argocd/
│   └── lgtm_app_of_apps.yaml
├── dashboards/
│   └── ci_runners_overview.json
├── docs/
│   └── datadog_to_lgtm_migration_notes.md
├── helmfile/
│   └── helmfile.yaml.gotmpl
├── karpenter/
│   └── ci_graviton_nodepool.yaml
├── scripts/
│   └── validate.py
├── terraform/
│   ├── outputs.tf
│   ├── s3_and_irsa.tf
│   ├── terraform.tfvars.example
│   ├── variables.tf
│   └── versions.tf
└── values/
    ├── arc_controller.yaml
    ├── arc_scale_set_graviton.yaml
    ├── grafana.yaml
    ├── loki.yaml
    ├── mimir.yaml
    └── tempo.yaml
```

## License

MIT License.
