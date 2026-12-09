#!/usr/bin/env python3
"""Account-scoped, metadata-only rotation readiness; never reads or writes secrets."""
import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import subprocess
from nova_config import load_config
from secret_rotation_review import aws, inspect, SCOPE

CLUSTER = "cloudstart-dev-cluster"
# Exact expected consumers, not an assertion that there are no other consumers.
AUTH = "cloudstart-dev/backend/authentication"
RUNTIME = "cloudstart-dev/database/runtime"
MIGRATOR = "cloudstart-dev/database/migrator"
GRAFANA = "cloudstart-dev/monitoring/grafana-admin"
EXPECTED = {
    "backend": {"DB_PASSWORD": (RUNTIME, "password"),
                "AUTH_JWT_SECRET_KEY": (AUTH, "AUTH_JWT_SECRET_KEY"),
                **{k: (AUTH, k) for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REDIRECT_URI",
                   "APPLE_CLIENT_ID", "APPLE_TEAM_ID", "APPLE_KEY_ID", "APPLE_PRIVATE_KEY", "APPLE_REDIRECT_URI")}},
    "grafana": {"GF_SECURITY_ADMIN_PASSWORD": (GRAFANA, "password"),
                "GF_DATABASE_PASSWORD": (GRAFANA, "database_password"),
                "GF_SECURITY_SECRET_KEY": (GRAFANA, "encryption_key")},
    "grafana-db-init": {"GRAFANA_DB_PASSWORD": (GRAFANA, "database_password")},
    "monitoring-bootstrap": {"GRAFANA_PASSWORD": (GRAFANA, "password")},
    "db-bootstrap": {"DB_RUNTIME_PASSWORD": (RUNTIME, "password"), "DB_MIGRATOR_PASSWORD": (MIGRATOR, "password")},
    "db-migration": {"DB_PASSWORD": (MIGRATOR, "password")},
}
FAMILIES = {"backend": ("backend",), "monitoring": ("grafana", "grafana-db-init", "monitoring-bootstrap"),
            "db-bootstrap": ("db-bootstrap",), "db-migration": ("db-migration",)}


def one(rows):
    if len(rows) != 1:
        raise ValueError("Expected one resource")
    return rows[0]


def signature(meta, account, region, name):
    info = inspect(meta, account, region, name, dt.datetime.now(dt.timezone.utc))
    if info["status"] == "BLOCKED" or info["rotation_enabled"]:
        raise ValueError("Secret pending, ambiguous, deleted, or managed by another rotation process")
    stages = meta["VersionIdsToStages"]
    current = one([v for v, tags in stages.items() if "AWSCURRENT" in tags])
    # Fingerprint version identifier only, not secret value.
    return {"name": name, "arn": meta["ARN"], "current_fingerprint": hashlib.sha256(current.encode()).hexdigest()}


def verify_definition(td, family, account, region, arns):
    expected_family = "cloudstart-dev-" + family
    prefix = f"arn:aws:ecs:{region}:{account}:task-definition/{expected_family}:"
    if td["family"] != expected_family or not td["taskDefinitionArn"].startswith(prefix) or td["status"] != "ACTIVE":
        raise ValueError("Task definition scope mismatch")
    rows = td["containerDefinitions"]
    containers = {c["name"]: c for c in rows}
    if len(rows) != len(containers):
        raise ValueError("Ambiguous container names")
    result = []
    for cname in FAMILIES[family]:
        container = containers[cname]
        bindings = container.get("secrets", [])
        names = [x["name"] for x in bindings]
        if len(names) != len(set(names)):
            raise ValueError("Ambiguous secret bindings")
        by_name = {x["name"]: x["valueFrom"] for x in bindings}
        env = {x["name"] for x in container.get("environment", [])}
        expected = dict(EXPECTED[cname])
        if cname == "backend":
            optional = {"AUTH_JWT_SECONDARY_KEY", "AUTH_JWT_SECONDARY_UNTIL"}
            present = optional & (set(by_name) | env)
            if present and present != optional:
                raise ValueError("Incomplete JWT rollover configuration")
            if present:
                expected.update({key: (AUTH, key) for key in optional})
        if cname == "monitoring-bootstrap" and "ZABBIX_PASSWORD" in (set(by_name) | env):
            expected["ZABBIX_PASSWORD"] = (GRAFANA, "zabbix_password")
        for key, (name, field) in expected.items():
            if key in env or by_name.get(key) != arns[name] + ":" + field + "::":
                raise ValueError("Missing, shadowed, pinned or unexpected secret binding")
            result.append({"container": cname, "variable": key, "secret": name, "field": field})
    return result


def review(account, region, call=aws):
    if call(region, "sts", "get-caller-identity")["Account"] != account:
        raise ValueError("AWS account mismatch")
    signatures = [signature(call(region, "secretsmanager", "describe-secret", "--secret-id", name),
                            account, region, name) for name in SCOPE]
    arns = {x["name"]: x["arn"] for x in signatures}
    service_names = ["cloudstart-dev-backend", "cloudstart-dev-monitoring"]
    response = call(region, "ecs", "describe-services", "--cluster", CLUSTER, "--services", *service_names)
    services = {s["serviceName"]: s for s in response["services"]}
    if response.get("failures") or len(response["services"]) != 2 or set(services) != set(service_names):
        raise ValueError("Service inventory incomplete")
    definitions = {}
    consumers = []
    for family in FAMILIES:
        if family in ("backend", "monitoring"):
            service = services["cloudstart-dev-" + family]
            if (service["status"] != "ACTIVE" or service["desiredCount"] < 1 or
                    service["runningCount"] != service["desiredCount"] or service["pendingCount"] != 0 or
                    len(service["deployments"]) != 1 or service["deployments"][0].get("rolloutState") != "COMPLETED"):
                raise ValueError("Service not stable")
            identifier = service["taskDefinition"]
        else:
            # Latest active one-shot family is inventory, not deployment provenance.
            identifier = "cloudstart-dev-" + family
        td = call(region, "ecs", "describe-task-definition", "--task-definition", identifier)["taskDefinition"]
        consumers.extend(verify_definition(td, family, account, region, arns))
        if family in ("backend", "monitoring") and td["taskDefinitionArn"] != identifier:
            raise ValueError("Unexpected active revision")
        definitions[family] = td["taskDefinitionArn"]
    after = [signature(call(region, "secretsmanager", "describe-secret", "--secret-id", name),
                       account, region, name) for name in SCOPE]
    if signatures != after:
        raise ValueError("Secret versions changed during review")
    reread = call(region, "ecs", "describe-services", "--cluster", CLUSTER, "--services", *service_names)
    latest = {s["serviceName"]: s for s in reread["services"]}
    if reread.get("failures") or len(reread["services"]) != 2 or set(latest) != set(services):
        raise ValueError("Service inventory changed")
    for name, old in services.items():
        new = latest[name]
        if any(new.get(k) != old.get(k) for k in ("taskDefinition", "status", "desiredCount", "runningCount", "pendingCount", "deployments")):
            raise ValueError("Service revision or deployment changed during review")
    if call(region, "sts", "get-caller-identity")["Account"] != account:
        raise ValueError("AWS account changed during review")
    return {"account": account, "region": region, "secrets": signatures,
            "task_definitions": definitions, "consumers": consumers, "status": "REVIEW_REQUIRED",
            "rotation_performed": False, "values_read": False, "session_continuity_verified": False,
            "all_consumers_verified": False, "database_auth_verified": False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account", required=True)
    a = p.parse_args()
    try:
        cfg = load_config()
        if a.account != cfg["EXPECTED_AWS_ACCOUNT_ID"]:
            raise ValueError("Selected account mismatch")
        result = review(a.account, cfg["AWS_REGION"])
        raw = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
        print(json.dumps({**result, "review_sha256": hashlib.sha256(raw).hexdigest()}, indent=2))
        return 2
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        print("Rotation readiness blocked: " + type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
