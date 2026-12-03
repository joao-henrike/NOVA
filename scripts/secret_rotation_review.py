#!/usr/bin/env python3
"""INF-31: metadata-only credential lifecycle review. Never reads secret values."""
import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from nova_config import load_config

SCOPE = {
    "cloudstart-dev/database/runtime": "postgres_runtime",
    "cloudstart-dev/database/migrator": "postgres_migrator",
    "cloudstart-dev/backend/authentication": "jwt_and_oauth",
    "cloudstart-dev/monitoring/grafana-admin": "grafana_admin_db_encryption",
}


def aws(region, *args):
    p = subprocess.run(["aws", *args, "--region", region, "--output", "json", "--no-cli-pager"],
                       capture_output=True, text=True, check=True, timeout=60)
    return json.loads(p.stdout)


def inspect(meta, account, region, name, now):
    if meta.get("Name") != name or not re.fullmatch(
            re.escape(f"arn:aws:secretsmanager:{region}:{account}:secret:{name}-") + r"[A-Za-z0-9]{6}",
            meta.get("ARN", "")):
        raise ValueError("Secret identity mismatch")
    versions = meta.get("VersionIdsToStages", {})
    current = [v for v, stages in versions.items() if "AWSCURRENT" in stages]
    pending = [v for v, stages in versions.items() if "AWSPENDING" in stages and "AWSCURRENT" not in stages]
    previous = [v for v, stages in versions.items() if "AWSPREVIOUS" in stages]
    changed = meta.get("LastChangedDate")
    age = None
    if changed:
        stamp = dt.datetime.fromisoformat(changed.replace("Z", "+00:00"))
        if stamp.tzinfo is not None:
            age = max(0, (now-stamp).days)
    blockers = []
    if meta.get("DeletedDate"):
        blockers.append("scheduled_deletion")
    if len(current) != 1:
        blockers.append("current_version_not_unique")
    if pending:
        blockers.append("pending_rotation_requires_review")
    return {"name": name, "category": SCOPE[name], "status": "BLOCKED" if blockers else "REVIEW_REQUIRED",
            "blockers": blockers, "rotation_enabled": meta.get("RotationEnabled") is True,
            "current_count": len(current), "previous_count": len(previous),
            "pending_count": len(pending), "last_change_age_days": age,
            "execution": "DISABLED"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account", required=True)
    a = p.parse_args()
    try:
        c = load_config()
        account, region = c["EXPECTED_AWS_ACCOUNT_ID"], c["AWS_REGION"]
        if a.account != account or aws(region, "sts", "get-caller-identity")["Account"] != account:
            raise ValueError("AWS identity mismatch")
        result = []
        for name in SCOPE:
            try:
                meta = aws(region, "secretsmanager", "describe-secret", "--secret-id", name)
                result.append(inspect(meta, account, region, name, dt.datetime.now(dt.timezone.utc)))
            except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
                result.append({"name": name, "status": "BLOCKED", "error": type(exc).__name__})
        blocked = any(x["status"] == "BLOCKED" for x in result)
        print(json.dumps({"status": "BLOCKED" if blocked else "REVIEW_REQUIRED",
                          "account": account, "region": region, "secrets": result,
                          "rotation_performed": False,
                          "note": "Age is secret metadata last-change age, not proof of last credential rotation."}, indent=2))
        return 1 if blocked else 2
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        print(f"Secret review blocked: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
