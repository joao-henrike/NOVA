#!/usr/bin/env python3
"""Narrow plan contract for new NOVA dev monitoring signals and Grafana TG."""
import argparse
import json
import re
import sys

PREFIX = "cloudstart-dev"
NAMESPACE = "NOVA/" + PREFIX + "/Monitoring"
FILTERS = {
    "cycle": ('{ $.event = "nova_monitoring_cycle" }', "CollectorCycle"),
    "failure": ('{ ($.event = "nova_monitoring_retry") || ($.event = "nova_monitoring_cycle" && $.status = "failed") }', "CollectorFailure"),
    "partial": ('{ $.event = "nova_monitoring_cycle" && $.status = "degraded" }', "CollectorDegraded"),
    "login": ('"password-auth.invalid"', "GrafanaInvalidPassword"),
}
# SNS changes require a separate reviewed infrastructure plan. This application
# delivery contract only covers the default no-notification profile.
ALARMS = {
    "collector_heartbeat_missing": ("collector-heartbeat-missing", "CollectorCycle", 900, 2, 2, 1, "LessThanThreshold", "breaching"),
    "collector_cycle_failure": ("collector-cycle-failure", "CollectorFailure", 900, 3, 2, 1, "GreaterThanOrEqualToThreshold", "notBreaching"),
    "grafana_login_failures": ("grafana-invalid-password", "GrafanaInvalidPassword", 300, 1, 1, 5, "GreaterThanOrEqualToThreshold", "notBreaching"),
    "collector_degraded_coverage": ("collector-degraded-coverage", "CollectorDegraded", 900, 3, 3, 1, "GreaterThanOrEqualToThreshold", "notBreaching"),
}
COMPUTED = {"id", "arn", "tags_all"}
TARGET = "aws_lb_target_group.grafana[0]"


def unknown(value):
    if isinstance(value, dict):
        return any(unknown(v) for v in value.values())
    if isinstance(value, list):
        return any(unknown(v) for v in value)
    return bool(value)


def equal_fields(after, expected):
    return all(after.get(k) == v for k, v in expected.items())


def empty(value):
    return value in (None, "", [], {}, "None")


def changed(before, after):
    return {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}


def validate_item(row):
    address, c = row["address"], row["change"]
    actions = c["actions"]
    before, after = c.get("before"), c.get("after")
    u = c.get("after_unknown", {})
    if row["mode"] != "managed" or not isinstance(after, dict) or not isinstance(u, dict):
        return False
    if any(unknown(v) for k, v in u.items() if k not in COMPUTED):
        return False
    if address == TARGET:
        return (actions == ["update"] and isinstance(before, dict)
                and before.get("name") == after.get("name") == PREFIX + "-grafana-tg"
                and after.get("load_balancing_cross_zone_enabled") == "true"
                and before.get("load_balancing_cross_zone_enabled") in ("false", "use_load_balancer_configuration", "true")
                and not (changed(before, after) - {"load_balancing_cross_zone_enabled"} - COMPUTED))
    if actions not in (["create"], ["update"]):
        return False
    if actions == ["create"] and before is not None:
        return False
    if actions == ["update"] and not isinstance(before, dict):
        return False

    match = re.fullmatch(r'aws_cloudwatch_log_metric_filter\.monitoring_signals\["([a-z]+)"\]', address)
    if match and match[1] in FILTERS:
        key = match[1]
        pattern, metric = FILTERS[key]
        expected = {"name": PREFIX + "-" + key, "log_group_name": "/ecs/" + PREFIX + "/monitoring",
                    "pattern": pattern}
        transforms = after.get("metric_transformation")
        if not equal_fields(after, expected) or not isinstance(transforms, list) or len(transforms) != 1:
            return False
        m = transforms[0]
        if not isinstance(m, dict) or not equal_fields(m, {"name": metric, "namespace": NAMESPACE, "value": "1"}):
            return False
        if any(not empty(m.get(k)) for k in ("dimensions", "default_value", "unit")):
            return False
        if after.get("apply_on_transformed_logs") not in (None, False) or any(not empty(after.get(k)) for k in ("field_selection_criteria", "emit_system_field_dimensions")):
            return False
        if before and (before.get("name") != expected["name"] or before.get("log_group_name") != expected["log_group_name"]):
            return False
        allowed = set(expected) | {"metric_transformation", "apply_on_transformed_logs", "field_selection_criteria", "emit_system_field_dimensions"} | COMPUTED
        return not (set(after) - allowed) and (before is None or not (changed(before, after) - allowed))

    key = address.removeprefix("aws_cloudwatch_metric_alarm.")
    if key not in ALARMS:
        return False
    suffix, metric, period, evaluations, points, threshold, comparison, missing = ALARMS[key]
    expected = {"alarm_name": PREFIX + "-" + suffix, "namespace": NAMESPACE, "metric_name": metric,
                "statistic": "Sum", "period": period, "evaluation_periods": evaluations,
                "datapoints_to_alarm": points, "threshold": threshold,
                "comparison_operator": comparison, "treat_missing_data": missing}
    if not equal_fields(after, expected) or after.get("actions_enabled") not in (None, True):
        return False
    optional_empty = {"alarm_actions", "ok_actions", "insufficient_data_actions", "metric_query",
                      "dimensions", "unit", "extended_statistic", "evaluate_low_sample_count_percentiles",
                      "threshold_metric_id"}
    if any(not empty(after.get(k)) for k in optional_empty):
        return False
    if before and (before.get("alarm_name") != expected["alarm_name"] or
                   any(not empty(before.get(k)) for k in ("alarm_actions", "ok_actions", "insufficient_data_actions"))):
        return False
    allowed = set(expected) | optional_empty | {"actions_enabled", "alarm_description", "tags"} | COMPUTED
    return not (set(after) - allowed) and (before is None or not (changed(before, after) - allowed))


def validate(plan, address):
    if plan.get("errored") or plan.get("complete") is False or not isinstance(plan.get("resource_changes"), list):
        return False
    rows = [r for r in plan["resource_changes"] if r.get("address") == address]
    return len(rows) == 1 and validate_item(rows[0])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan")
    p.add_argument("address")
    a = p.parse_args()
    try:
        with open(a.plan, encoding="utf-8") as f:
            ok = validate(json.load(f), a.address)
        if not ok:
            raise ValueError("Unexpected monitoring plan")
        print("ALLOWED: narrow monitoring signal or cross-zone contract")
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        print("BLOCKED: unreviewed monitoring signal or cross-zone attributes", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
