#!/usr/bin/env python3
"""INF-27: read-only sandbox acceptance with explicit scope and honest coverage."""
import argparse
import datetime as dt
import decimal
import json
import os
import pathlib
import re
import subprocess
import sys
from nova_config import load_config


def aws(region, *args):
    result = subprocess.run(
        ["aws", *args, "--region", region, "--output", "json", "--no-cli-pager"],
        capture_output=True, text=True, check=True, timeout=120,
    )
    return json.loads(result.stdout)


def scope(config, sandbox, protected, actual):
    if not all(re.fullmatch(r"[0-9]{12}", x) for x in (sandbox, protected, actual)):
        raise ValueError("Invalid account")
    if sandbox == protected or sandbox != actual or sandbox != config["EXPECTED_AWS_ACCOUNT_ID"]:
        raise ValueError("Sandbox must be distinct from protected account and match STS and configuration")
    if config["AWS_REGION"] != "us-east-1" or config.get("TF_STATE_BUCKET") != f"cloudstart-nova-terraform-state-{sandbox}" or config.get("TF_STATE_KEY") != "cloudstart/dev/terraform.tfstate":
        raise ValueError("Invalid sandbox state scope")
    return sandbox


def budget_check(budget, cap):
    limit = budget["BudgetLimit"]
    actual = budget["CalculatedSpend"]["ActualSpend"]
    cap = decimal.Decimal(str(cap))
    ceiling = decimal.Decimal(limit["Amount"])
    spent = decimal.Decimal(actual["Amount"])
    if not all(x.is_finite() for x in (cap, ceiling, spent)):
        raise ValueError("Invalid budget amount")
    if budget["BudgetType"] != "COST" or budget["TimeUnit"] != "MONTHLY":
        raise ValueError("Monthly cost budget required")
    if limit["Unit"] != "USD" or actual["Unit"] != "USD" or not 0 <= spent < ceiling <= cap or cap <= 0:
        raise ValueError("Budget unavailable, exceeded or above approved ceiling")
    return {"limit_usd": str(ceiling), "reported_spend_usd": str(spent),
            "note": "Budgets data may lag; this is not a hard spending cap."}


def services_check(data):
    if data.get("failures"):
        raise ValueError("ECS reported failures")
    expected = {"cloudstart-dev-frontend": 2, "cloudstart-dev-backend": 2, "cloudstart-dev-monitoring": 1}
    items = data["services"]
    if len(items) != 3 or {x["serviceName"] for x in items} != set(expected):
        raise ValueError("Unexpected ECS services")
    result = {}
    for item in items:
        name = item["serviceName"]
        desired = item["desiredCount"]
        deployments = item["deployments"]
        if (item["status"] != "ACTIVE" or desired < expected[name]
                or item["runningCount"] != desired or item["pendingCount"] != 0
                or len(deployments) != 1 or deployments[0]["status"] != "PRIMARY"
                or deployments[0].get("rolloutState") != "COMPLETED"
                or deployments[0]["taskDefinition"] != item["taskDefinition"]):
            raise ValueError("ECS service not stable at expected revision")
        if name.endswith("monitoring") and desired != 1:
            raise ValueError("Monitoring must remain singleton")
        result[name] = desired
    return result


def targets_check(data, expected):
    if len(data) != expected or any(x["TargetHealth"]["State"] != "healthy" for x in data):
        raise ValueError("Target count or health mismatch")
    return expected


def databases_check(data):
    names = {"cloudstart-dev-db", "cloudstart-dev-monitoring-db"}
    selected = [x for x in data if x["DBInstanceIdentifier"] in names]
    if len(selected) != 2 or {x["DBInstanceIdentifier"] for x in selected} != names:
        raise ValueError("Expected both NOVA databases")
    for item in selected:
        if item["DBInstanceStatus"] != "available" or not item["StorageEncrypted"] or item["PubliclyAccessible"] or item["Engine"] != "postgres":
            raise ValueError("Database health or security requirement failed")
    return {"available_private_encrypted": 2}


def plan_check(data):
    if data.get("errored") or data.get("complete") is not True:
        raise ValueError("Plan must be complete and error-free")
    if not isinstance(data.get("resource_changes"), list) or not data.get("prior_state"):
        raise ValueError("Plan evidence is incomplete")
    if any(x["mode"] == "managed" and x["change"]["actions"] != ["no-op"] for x in data["resource_changes"]):
        raise ValueError("Managed resource changes detected")
    return {"managed_changes": 0, "note": "Plan content reviewed; source account and independent repeated deployment require separate evidence."}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sandbox-account", required=True)
    p.add_argument("--protected-account", required=True)
    p.add_argument("--budget-name", required=True)
    p.add_argument("--max-usd", required=True)
    p.add_argument("--phase", choices=["preflight", "postdeploy"], required=True)
    p.add_argument("--evidence-dir", type=pathlib.Path, required=True)
    a = p.parse_args()
    os.umask(0o077)
    try:
        cfg = load_config()
        region = cfg["AWS_REGION"]
        account = scope(cfg, a.sandbox_account, a.protected_account,
                        aws(region, "sts", "get-caller-identity")["Account"])
        path = a.evidence_dir.resolve()
        repo = pathlib.Path(__file__).resolve().parents[1]
        if path.is_relative_to(repo) and not path.is_relative_to(repo / ".deploy"):
            raise ValueError("Use ignored .deploy or a private external directory")
        path.mkdir(mode=0o700, exist_ok=False)
    except Exception as exc:
        print(f"Preflight rejected: {type(exc).__name__}", file=sys.stderr)
        return 1
    checks = []
    def run(name, fn):
        try:
            checks.append({"check": name, "status": "PASS", "result": fn()})
        except Exception as exc:
            checks.append({"check": name, "status": "FAIL", "error": type(exc).__name__})
    run("monthly_budget", lambda: budget_check(aws(region, "budgets", "describe-budget",
        "--account-id", account, "--budget-name", a.budget_name)["Budget"], a.max_usd))
    def state_metadata():
        bucket = cfg["TF_STATE_BUCKET"]
        common = ("--bucket", bucket, "--expected-bucket-owner", account)
        if aws(region, "s3api", "get-bucket-versioning", *common)["Status"] != "Enabled":
            raise ValueError("Versioning not enabled")
        public = aws(region, "s3api", "get-public-access-block", *common)["PublicAccessBlockConfiguration"]
        if not all(public.get(k) is True for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")):
            raise ValueError("Public access block incomplete")
        return {"versioned": True, "public_access_blocked": True}
    run("state_bucket_protection", state_metadata)
    if a.phase == "postdeploy" and not any(x["status"] == "FAIL" for x in checks):
        run("ecs_stability", lambda: services_check(aws(region, "ecs", "describe-services",
            "--cluster", "cloudstart-dev-cluster", "--services", "cloudstart-dev-frontend",
            "cloudstart-dev-backend", "cloudstart-dev-monitoring")))
        run("rds_health", lambda: databases_check(aws(region, "rds", "describe-db-instances")["DBInstances"]))
        stable = next((x["result"] for x in checks if x["check"] == "ecs_stability" and x["status"] == "PASS"), {})
        for service in ("frontend", "backend", "grafana"):
            def check_targets(service=service):
                component = "monitoring" if service == "grafana" else service
                desired = stable["cloudstart-dev-" + component]
                tg = aws(region, "elbv2", "describe-target-groups", "--names", f"cloudstart-dev-{service}-tg")["TargetGroups"][0]
                data = aws(region, "elbv2", "describe-target-health", "--target-group-arn", tg["TargetGroupArn"])
                return {"healthy": targets_check(data["TargetHealthDescriptions"], desired)}
            run("targets_" + service, check_targets)
    else:
        for name in ("ecs_stability", "rds_health", "targets_frontend", "targets_backend", "targets_grafana"):
            checks.append({"check": name, "status": "SKIP"})
    for name in ("deploy_first", "deploy_repeat", "reconciled_plan", "authenticated_functionality",
                 "shutdown_resume", "snapshot_restore_data", "controlled_teardown", "final_cost_review"):
        checks.append({"check": name, "status": "SKIP", "reason": "Requires separate authorized execution and evidence"})
    report = {"schema": 1, "account": account, "protected_account": a.protected_account,
              "region": region, "phase": a.phase, "utc": dt.datetime.now(dt.timezone.utc).isoformat(),
              "checks": checks, "overall": "FAIL" if any(x["status"] == "FAIL" for x in checks) else "PARTIAL"}
    with (path / "report.json").open("x") as out:
        json.dump(report, out, indent=2)
    print(json.dumps(report, indent=2))
    return 1 if report["overall"] == "FAIL" else 2


if __name__ == "__main__":
    sys.exit(main())
