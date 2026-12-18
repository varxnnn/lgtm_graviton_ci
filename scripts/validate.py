#!/usr/bin/env python3
"""Stdlib-only cross-file consistency validator for lgtm_graviton_ci."""

from __future__ import annotations

import json
import pathlib
import re
import sys


ROOT = pathlib.Path(__file__).resolve().parent.parent


def read_text(rel_path: str) -> str:
    path = ROOT / rel_path
    if not path.is_file():
        raise AssertionError(f"missing required file: {rel_path}")
    return path.read_text(encoding="utf-8")


def check_basic_yaml_hygiene(rel_paths: list[str]) -> None:
    for rel in rel_paths:
        text = read_text(rel)
        for lineno, line in enumerate(text.splitlines(), start=1):
            if "\t" in line:
                raise AssertionError(f"{rel}:{lineno}: tab character found in YAML")
        if "\r\n" in text:
            raise AssertionError(f"{rel}: CRLF line endings detected")


def check_dashboard(expected_uid: str) -> None:
    raw = read_text("dashboards/ci_runners_overview.json")
    data = json.loads(raw)

    panels = data.get("panels", [])
    if len(panels) < 4:
        raise AssertionError(f"expected at least 4 dashboard panels, found {len(panels)}")

    required_metrics = [
        "gha_job_startup_duration_seconds_bucket",
        "gha_assigned_jobs",
        "gha_running_jobs",
        "gha_registered_runners",
        "gha_desired_runners",
    ]
    all_exprs: list[str] = []

    for panel in panels:
        if "gridPos" not in panel or not all(k in panel["gridPos"] for k in ("x", "y", "w", "h")):
            raise AssertionError(f"panel {panel.get('id')} missing valid gridPos")
        ds = panel.get("datasource", {})
        if ds.get("uid") not in (expected_uid, "${DS_MIMIR}"):
            raise AssertionError(f"panel {panel.get('id')} datasource uid {ds.get('uid')!r} != {expected_uid!r}")
        for target in panel.get("targets", []):
            tds = target.get("datasource", {})
            if tds.get("uid") not in (expected_uid, "${DS_MIMIR}"):
                raise AssertionError(f"panel {panel.get('id')} target datasource mismatch: {tds!r}")
            expr = target.get("expr", "")
            if not expr:
                raise AssertionError(f"panel {panel.get('id')} target has empty expr")
            all_exprs.append(expr)

    joined = "\n".join(all_exprs)
    for metric in required_metrics:
        if metric not in joined:
            raise AssertionError(f"dashboard missing ARC metric {metric}")


def check_cross_file_consistency() -> None:
    grafana_vals = read_text("values/grafana.yaml")
    alerts_yaml = read_text("alerts/ci_runner_alerts.yaml")
    helmfile = read_text("helmfile/helmfile.yaml.gotmpl")
    arc_scale_set = read_text("values/arc_scale_set_graviton.yaml")
    rbac_yaml = read_text("arc/prescaler_rbac.yaml")
    cron_yaml = read_text("arc/prescaler_cronjobs.yaml")
    nodepool_yaml = read_text("karpenter/ci_graviton_nodepool.yaml")
    loki_vals = read_text("values/loki.yaml")
    mimir_vals = read_text("values/mimir.yaml")
    tempo_vals = read_text("values/tempo.yaml")
    tf_s3 = read_text("terraform/s3_and_irsa.tf")

    # 1. Verify Mimir datasource UID consistency across Grafana values, alerts, and dashboard.
    uid_match = re.search(r"-\s*name:\s*Mimir\s*\n\s*type:\s*prometheus\s*\n\s*uid:\s*(\S+)", grafana_vals)
    if not uid_match:
        raise AssertionError("values/grafana.yaml missing Mimir datasource uid")
    mimir_uid = uid_match.group(1)

    if f"datasourceUid: {mimir_uid}" not in alerts_yaml:
        raise AssertionError(f"alerts/ci_runner_alerts.yaml missing datasourceUid: {mimir_uid}")
    if not alerts_yaml.lstrip().startswith("#") and not alerts_yaml.lstrip().startswith("alerting:"):
        raise AssertionError("alerts/ci_runner_alerts.yaml must define top-level alerting: key")
    if "\nalerting:" not in "\n" + alerts_yaml:
        raise AssertionError("alerts/ci_runner_alerts.yaml missing alerting: unified provisioning key")

    check_dashboard(mimir_uid)

    # 2. Verify namespaces match across helmfile, RBAC, CronJobs, and Terraform.
    for expected in ("namespace: observability", "namespace: arc-systems", "namespace: arc-runners"):
        if expected not in helmfile:
            raise AssertionError(f"helmfile/helmfile.yaml.gotmpl missing {expected}")
    if 'namespace: arc-runners' not in rbac_yaml or 'namespace: arc-runners' not in cron_yaml:
        raise AssertionError("prescaler RBAC and CronJobs must target arc-runners namespace")
    if 'namespace       = "observability"' not in tf_s3:
        raise AssertionError("terraform/s3_and_irsa.tf Pod Identity must target observability namespace")

    # 3. Verify runner scale set name matches across ARC values, RBAC, and CronJobs.
    scale_set_match = re.search(r'runnerScaleSetName:\s*"([^"]+)"', arc_scale_set)
    if not scale_set_match:
        raise AssertionError("values/arc_scale_set_graviton.yaml missing runnerScaleSetName")
    scale_set_name = scale_set_match.group(1)
    if f'resourceNames: ["{scale_set_name}"]' not in rbac_yaml:
        raise AssertionError(f"arc/prescaler_rbac.yaml must scope resourceNames to [{scale_set_name}]")
    if scale_set_name not in cron_yaml:
        raise AssertionError(f"arc/prescaler_cronjobs.yaml must patch {scale_set_name}")
    if ":latest" in arc_scale_set:
        raise AssertionError("values/arc_scale_set_graviton.yaml must pin runner image tag instead of :latest")

    # 4. Verify Karpenter CI NodePool taint matches ARC runner toleration.
    if "key: workload-class" not in nodepool_yaml or "value: ci" not in nodepool_yaml:
        raise AssertionError("karpenter/ci_graviton_nodepool.yaml missing workload-class=ci taint")
    if "workload-class: ci" not in arc_scale_set or "value: ci" not in arc_scale_set:
        raise AssertionError("values/arc_scale_set_graviton.yaml missing workload-class=ci selector/toleration")

    # 5. Verify S3 bucket names match Terraform bucket_prefix defaults.
    for bucket in ("example-123456789012-obs-loki", "example-123456789012-obs-mimir", "example-123456789012-obs-tempo"):
        if bucket not in (loki_vals + mimir_vals + tempo_vals):
            raise AssertionError(f"expected S3 bucket placeholder {bucket} in values/")


def main() -> int:
    yaml_files = [
        "alerts/ci_runner_alerts.yaml",
        "arc/prescaler_cronjobs.yaml",
        "arc/prescaler_rbac.yaml",
        "argocd/lgtm_app_of_apps.yaml",
        "karpenter/ci_graviton_nodepool.yaml",
        "values/arc_controller.yaml",
        "values/arc_scale_set_graviton.yaml",
        "values/grafana.yaml",
        "values/loki.yaml",
        "values/mimir.yaml",
        "values/tempo.yaml",
    ]
    check_basic_yaml_hygiene(yaml_files)
    check_cross_file_consistency()
    print(f"Validation passed across {len(yaml_files)} YAML files, dashboard JSON, and cross-file references.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
