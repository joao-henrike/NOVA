#!/usr/bin/env python3
"""Reject unexpected infrastructure changes during separately approved HTTPS migration."""
import argparse
import json

ALLOWED = {
    "aws_lb_listener.http[0]": {("update",)},
    "aws_lb_listener.https[0]": {("create",), ("update",)},
    "aws_lb_listener_rule.backend[0]": {("delete", "create"), ("create", "delete")},
    "aws_lb_listener_rule.grafana[0]": {("delete", "create"), ("create", "delete")},
    "aws_vpc_security_group_ingress_rule.alb_https[0]": {("create",)},
    "aws_ecs_task_definition.backend": {("delete", "create"), ("create", "delete")},
    "aws_ecs_task_definition.monitoring": {("delete", "create"), ("create", "delete")},
    "aws_ecs_service.backend": {("update",)},
    "aws_ecs_service.monitoring": {("update",)},
}


def validate(plan):
    if not isinstance(plan.get("resource_changes"), list):
        raise ValueError("Invalid or incomplete Terraform plan")
    if plan.get("errored") or plan.get("complete") is False:
        raise ValueError("Incomplete or errored plan")
    for item in plan["resource_changes"]:
        actions = tuple(item["change"]["actions"])
        if item["mode"] != "managed" or actions == ("no-op",):
            continue
        address = item["address"]
        if actions not in ALLOWED.get(address, set()):
            raise ValueError(f"Unexpected TLS migration action: {address}: {actions}")
        print(f"REVIEW {address}: {','.join(actions)}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan_json")
    a = p.parse_args()
    try:
        with open(a.plan_json, encoding="utf-8") as stream:
            validate(json.load(stream))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        p.exit(1, f"TLS plan rejected: {exc}\n")
    print("TLS address/action guard passed; detailed attribute review still required")


if __name__ == "__main__":
    main()
