#!/usr/bin/env python3
"""Read-only, selected-account monitoring recovery status, no secret values."""
import json
import sys
import subprocess
from nova_config import load_config
from secret_rotation_review import aws, inspect
import datetime as dt

def main():
    try:
        cfg = load_config()
        account, region = cfg["EXPECTED_AWS_ACCOUNT_ID"], cfg["AWS_REGION"]
        if aws(region, "sts", "get-caller-identity")["Account"] != account:
            raise ValueError("Account mismatch")
        services = aws(region, "ecs", "describe-services", "--cluster", "cloudstart-dev-cluster",
                       "--services", "cloudstart-dev-monitoring")
        if services.get("failures") or len(services["services"]) != 1:
            raise ValueError("Monitoring service missing")
        s = services["services"][0]
        name = "cloudstart-dev/monitoring/grafana-admin"
        metadata = inspect(aws(region, "secretsmanager", "describe-secret", "--secret-id", name),
                           account, region, name, dt.datetime.now(dt.timezone.utc))
        db = aws(region, "rds", "describe-db-instances", "--db-instance-identifier",
                 "cloudstart-dev-monitoring-db")["DBInstances"][0]
        result = {"account": account, "service": {k:s[k] for k in ("status","desiredCount","runningCount","pendingCount","taskDefinition")},
                  "database_status": db["DBInstanceStatus"], "secret_metadata": metadata,
                  "authenticated_login_verified": False, "mutation_performed": False}
        print(json.dumps(result, indent=2))
        return 2 if metadata["status"] != "BLOCKED" and s["runningCount"] == 1 and db["DBInstanceStatus"] == "available" else 1
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        print("Monitoring status blocked: " + type(exc).__name__, file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
