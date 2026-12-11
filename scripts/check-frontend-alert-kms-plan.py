#!/usr/bin/env python3
"""Allow only the reviewed CloudWatch-to-frontend-SNS KMS policy addition."""
import json
import re
import sys


def normalized(value):
    if isinstance(value, dict):
        return {k: normalized(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted((normalized(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
    return value


def policy(value):
    doc = json.loads(value)
    if doc.get("Version") != "2012-10-17" or not isinstance(doc.get("Statement"), list):
        raise ValueError("Unexpected policy")
    statements = doc.pop("Statement")
    by_sid = {s["Sid"]: s for s in statements}
    if len(by_sid) != len(statements):
        raise ValueError("Duplicate statement")
    return normalized(doc), normalized(by_sid)


def validate(plan):
    rows = [r for r in plan["resource_changes"]
            if r["address"] == "aws_kms_key.monitoring_task_events"]
    if len(rows) != 1 or plan.get("errored") or plan.get("complete") is False:
        return False
    row = rows[0]
    c = row["change"]
    before, after = c["before"], c["after"]
    if row["mode"] != "managed" or c["actions"] != ["update"]:
        return False
    if any(v for v in c.get("after_unknown", {}).values()):
        return False
    if {k: v for k, v in before.items() if k != "policy"} != {k: v for k, v in after.items() if k != "policy"}:
        return False
    match = re.fullmatch(r"arn:aws:kms:us-east-1:(\d{12}):key/[a-zA-Z0-9-]+", before["arn"])
    if not match:
        return False
    account = match[1]
    old_meta, old = policy(before["policy"])
    new_meta, new = policy(after["policy"])
    sid = "AllowCloudWatchAlarmsForFrontendSNS"
    expected = normalized({
        "Sid": sid, "Effect": "Allow",
        "Principal": {"Service": "cloudwatch.amazonaws.com"},
        "Action": ["kms:Decrypt", "kms:GenerateDataKey*"], "Resource": "*",
        "Condition": {
            "StringEquals": {"aws:SourceAccount": account},
            "ArnLike": {"aws:SourceArn": f"arn:aws:cloudwatch:us-east-1:{account}:alarm:cloudstart-dev-frontend-no-healthy-targets"},
        },
    })
    return old_meta == new_meta and sid not in old and new == {**old, sid: expected}


def main():
    try:
        with open(sys.argv[1], encoding="utf-8") as stream:
            allowed = validate(json.load(stream))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        allowed = False
    print("ALLOWED: scoped frontend alert KMS policy addition" if allowed
          else "BLOCKED: unexpected KMS policy or resource change")
    return 0 if allowed else 1


if __name__ == "__main__":
    sys.exit(main())
