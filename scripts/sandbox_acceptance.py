#!/usr/bin/env python3
"""INF-27: read-only sandbox acceptance with explicit scope and honest coverage."""
import argparse
import datetime as dt
import decimal
import hashlib
import stat
import time
import json
import os
import pathlib
import re
import subprocess
import sys
from nova_config import load_config
from grafana_external_probe import run_probe, validate_host
from state_protection_review import review as state_review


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


def checkout_identity(repo):
    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                              text=True, check=True, timeout=15).stdout.strip()
    commit = git("rev-parse", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or git("status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("Acceptance requires a clean exact checkout")
    return commit


def monitoring_task_check(response, expected_revision):
    if response.get("failures") or len(response["tasks"]) != 1:
        raise ValueError("Expected one running monitoring task")
    task = response["tasks"][0]
    if task["taskDefinitionArn"] != expected_revision or task["lastStatus"] != "RUNNING" or task["healthStatus"] != "HEALTHY":
        raise ValueError("Monitoring task revision or health mismatch")
    rows = task["containers"]
    containers = {c["name"]: c for c in rows}
    if len(rows) != 5 or set(containers) != {"grafana", "zabbix-web", "zabbix-server", "grafana-db-init", "monitoring-bootstrap"}:
        raise ValueError("Unexpected monitoring containers")
    for name in ("grafana", "zabbix-web", "monitoring-bootstrap"):
        if containers[name]["lastStatus"] != "RUNNING" or containers[name]["healthStatus"] != "HEALTHY":
            raise ValueError("Required container unhealthy")
    init = containers["grafana-db-init"]
    if init["lastStatus"] != "STOPPED" or init.get("exitCode") != 0 or containers["zabbix-server"]["lastStatus"] != "RUNNING":
        raise ValueError("Database initialization or Zabbix failure")
    return task["taskArn"]


def collection_check(events, now):
    # Use the most recent structured event, including retries. A stale success
    # or a newer failed cycle is not evidence of a healthy collector.
    candidates = []
    for e in events:
        try:
            data = json.loads(e["message"])
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("event") in {"nova_monitoring_cycle", "nova_monitoring_retry"}:
            candidates.append((e["timestamp"], data))
    if not candidates:
        raise ValueError("No structured collector evidence")
    ts, data = max(candidates, key=lambda x: x[0])
    if not 0 <= now - ts / 1000 <= 1800 or data.get("status") not in {"ok", "degraded"} or data.get("errors") != 0:
        raise ValueError("Latest collector cycle failed or stale")
    keys = ("expected", "available", "fresh", "missing", "stale", "not_applicable")
    counts = {k: data[k] for k in keys}
    if any(type(v) is not int or v < 0 for v in counts.values()):
        raise ValueError("Invalid collector counters")
    if (counts["fresh"] <= 0 or counts["available"] != counts["fresh"] + counts["stale"]
            or counts["expected"] != counts["available"] + counts["missing"]):
        raise ValueError("Inconsistent collector coverage")
    if (data["status"] == "degraded") != bool(counts["missing"] or counts["stale"]):
        raise ValueError("Inconsistent collector status")
    return {"coverage": data["status"], **counts, "age_seconds": int(now-ts/1000)}


def http_contract(host, tls, run=subprocess.run):
    validate_host(host)
    routes = {"/": 200, "/health": 200, "/api/health": 200,
              "/api/info": 200, "/api/health/db": 200, "/api/items": 401}
    scheme = "https" if tls else "http"
    for route, expected in routes.items():
        p = run(["curl", "--disable", "--noproxy", "*", "--silent", "--show-error",
                 "--connect-timeout", "5", "--max-time", "15", "--output", "/dev/null",
                 "--write-out", "%{http_code}", f"{scheme}://{host}{route}"],
                capture_output=True, text=True, timeout=20)
        if p.returncode or p.stdout.strip() != str(expected):
            raise ValueError("Public application route failed")
    return {"routes_checked": len(routes), "transport": scheme, "authenticated": False}


def plan_artifact(path, expected_sha):
    # A local plan may contain secrets. Read privately; never copy into reports.
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
        raise ValueError("Expected SHA-256 required")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("Private owned plan JSON required")
        raw = f.read()
    if hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError("Plan evidence hash mismatch")
    result = plan_check(json.loads(raw))
    return {**result, "sha256": expected_sha, "provenance_verified": False}


def summary(checks):
    totals = {key: sum(x["status"] == key for x in checks) for key in ("PASS", "FAIL", "WARN", "SKIP")}
    return totals, "FAIL" if totals["FAIL"] else "PARTIAL" if totals["WARN"] or totals["SKIP"] else "PASS"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sandbox-account", required=True)
    p.add_argument("--protected-account", required=True)
    p.add_argument("--budget-name", required=True)
    p.add_argument("--max-usd", required=True)
    p.add_argument("--phase", choices=["preflight", "postdeploy"], required=True)
    p.add_argument("--evidence-dir", type=pathlib.Path, required=True)
    p.add_argument("--domain", help="Reviewed HTTPS hostname, if configured")
    p.add_argument("--plan-json", type=pathlib.Path)
    p.add_argument("--plan-sha256")
    a = p.parse_args()
    os.umask(0o077)
    try:
        cfg = load_config()
        region = cfg["AWS_REGION"]
        account = scope(cfg, a.sandbox_account, a.protected_account,
                        aws(region, "sts", "get-caller-identity")["Account"])
        if bool(a.plan_json) != bool(a.plan_sha256):
            raise ValueError("Plan and hash must be provided together")
        path = a.evidence_dir.resolve()
        repo = pathlib.Path(__file__).resolve().parents[1]
        commit = checkout_identity(repo)
        if path.is_relative_to(repo) and not path.is_relative_to(repo / ".deploy"):
            raise ValueError("Use ignored .deploy or a private external directory")
        path.mkdir(mode=0o700, exist_ok=False)
    except Exception as exc:
        print(f"Preflight rejected: {type(exc).__name__}", file=sys.stderr)
        return 1
    checks = []
    def run(name, fn, warning=None):
        try:
            result = fn()
            status = "WARN" if warning and warning(result) else "PASS"
            checks.append({"check": name, "status": status, "result": result})
            return result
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
    def backend_security():
        result = state_review(aws, account, region, cfg["TF_STATE_BUCKET"])
        if result["status"] != "PASS":
            raise ValueError("Backend protection incomplete")
        return result
    run("state_backend_security", backend_security)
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
        def task_evidence():
            svc = aws(region, "ecs", "describe-services", "--cluster", "cloudstart-dev-cluster",
                      "--services", "cloudstart-dev-monitoring")["services"]
            if len(svc) != 1 or svc[0]["serviceName"] != "cloudstart-dev-monitoring":
                raise ValueError("Missing monitoring service")
            tasks = aws(region, "ecs", "list-tasks", "--cluster", "cloudstart-dev-cluster",
                        "--service-name", "cloudstart-dev-monitoring", "--desired-status", "RUNNING")["taskArns"]
            if len(tasks) != 1:
                raise ValueError("Monitoring task count mismatch")
            detail = aws(region, "ecs", "describe-tasks", "--cluster", "cloudstart-dev-cluster", "--tasks", tasks[0])
            task = monitoring_task_check(detail, svc[0]["taskDefinition"])
            return {"task_arn": task, "task_definition": svc[0]["taskDefinition"]}
        task = run("monitoring_containers", task_evidence)
        if task:
            def current_collection():
                stream = "monitoring-bootstrap/monitoring-bootstrap/" + task["task_arn"].rsplit("/", 1)[-1]
                now = time.time()
                data = aws(region, "logs", "filter-log-events", "--log-group-name", "/ecs/cloudstart-dev/monitoring",
                           "--log-stream-names", stream, "--start-time", str(int((now-1800)*1000)))
                return collection_check(data["events"], now)
            run("monitoring_collection", current_collection, lambda r: r["coverage"] == "degraded")
        else:
            checks.append({"check": "monitoring_collection", "status": "SKIP", "reason": "Task evidence failed"})
        def public_alb():
            rows = aws(region, "elbv2", "describe-load-balancers", "--names", "cloudstart-dev-alb")["LoadBalancers"]
            if len(rows) != 1 or rows[0]["State"]["Code"] != "active" or rows[0]["Scheme"] != "internet-facing":
                raise ValueError("Expected active public ALB")
            listeners = aws(region, "elbv2", "describe-listeners", "--load-balancer-arn", rows[0]["LoadBalancerArn"])["Listeners"]
            tls = any(x["Protocol"] == "HTTPS" and x["Port"] == 443 for x in listeners)
            if tls != bool(a.domain):
                raise ValueError("Approved domain must match deployed TLS mode")
            return {"dns": rows[0]["DNSName"], "tls": tls}
        alb = run("public_alb", public_alb)
        if alb:
            run("public_http_contract", lambda: http_contract(a.domain or alb["dns"], alb["tls"]))
            def grafana():
                result = run_probe(alb["dns"], a.domain)
                if result["status"] != "PASS":
                    raise ValueError("Grafana external probe failed")
                return {"checks": len(result["results"]), "scope": result["probe_scope"], "transport": result["scheme"]}
            run("grafana_external", grafana)
            checks.append({"check": "trusted_tls", "status": "PASS" if alb["tls"] and
                           any(x["check"]=="grafana_external" and x["status"]=="PASS" for x in checks) else "WARN",
                           "reason": "Public HTTP is not suitable for authentication" if not alb["tls"] else "TLS checked by external probe"})
        else:
            for name in ("public_http_contract", "grafana_external", "trusted_tls"):
                checks.append({"check": name, "status": "SKIP", "reason": "ALB evidence failed"})
    else:
        for name in ("ecs_stability", "rds_health", "targets_frontend", "targets_backend", "targets_grafana",
                     "monitoring_containers", "monitoring_collection", "public_alb", "public_http_contract", "grafana_external", "trusted_tls"):
            checks.append({"check": name, "status": "SKIP"})
    if a.plan_json:
        run("local_plan_content", lambda: plan_artifact(a.plan_json, a.plan_sha256))
    else:
        checks.append({"check": "local_plan_content", "status": "SKIP"})
    for name in ("deploy_first", "deploy_repeat", "reconciled_plan", "authenticated_functionality",
                 "shutdown_resume", "snapshot_restore_data", "controlled_teardown", "final_cost_review"):
        checks.append({"check": name, "status": "SKIP", "reason": "Requires separate authorized execution and evidence"})
    # A changed checkout invalidates the evidence binding.
    run("checkout_unchanged", lambda: {"commit": commit} if checkout_identity(repo) == commit
        else (_ for _ in ()).throw(ValueError("Checkout changed")))
    totals, overall = summary(checks)
    report = {"schema": 2, "account": account, "protected_account": a.protected_account,
              "region": region, "phase": a.phase, "commit": commit, "utc": dt.datetime.now(dt.timezone.utc).isoformat(),
              "checks": checks, "totals": totals, "overall": overall}
    raw = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode()
    with (path / "report.json").open("xb") as out:
        out.write(raw)
        out.flush()
        os.fsync(out.fileno())
    with (path / "report.sha256").open("x") as out:
        out.write(hashlib.sha256(raw).hexdigest() + "  report.json\n")
    print(raw.decode(), end="")
    return {"FAIL": 1, "PARTIAL": 2, "PASS": 0}[overall]


if __name__ == "__main__":
    sys.exit(main())
