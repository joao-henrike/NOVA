"""Read-only AWS Budgets configuration audit; never creates alerts or sends messages."""
import math


def review(call, account, name, approved_cap):
    if not math.isfinite(approved_cap) or approved_cap <= 0:
        raise ValueError("Approved monthly cap must be positive and finite")
    b = call("budgets", "describe-budget", account_id=account, budget_name=name)["Budget"]
    limit = float(b["BudgetLimit"]["Amount"])
    unit = b["BudgetLimit"]["Unit"]
    checks = {"monthly_cost_usd": b["BudgetType"] == "COST" and b["TimeUnit"] == "MONTHLY" and unit == "USD",
              "within_approved_cap": math.isfinite(limit) and 0 < limit <= approved_cap}
    notifications = []
    token = None
    seen = set()
    for _ in range(20):
        data = call("budgets", "describe-notifications-for-budget", account_id=account, budget_name=name, next_token=token)
        notifications.extend(data.get("Notifications", []))
        token = data.get("NextToken")
        if not token:
            break
        if token in seen:
            raise RuntimeError("Budget notification pagination loop")
        seen.add(token)
    else:
        raise RuntimeError("Budget notification inventory truncated")
    configured = []
    for n in notifications:
        # A configured recipient is not proof of delivery or confirmation.
        req = {k:n[k] for k in ("NotificationType","ComparisonOperator","Threshold","ThresholdType")}
        token, seen, count = None, set(), 0
        for _ in range(20):
            response = call("budgets", "describe-subscribers-for-notification",
                            account_id=account, budget_name=name, notification=req, next_token=token)
            count += len(response.get("Subscribers", []))
            token = response.get("NextToken")
            if not token:
                break
            if token in seen:
                raise RuntimeError("Budget subscriber pagination loop")
            seen.add(token)
        else:
            raise RuntimeError("Budget subscriber inventory truncated")
        configured.append({"type":n["NotificationType"], "comparison":n["ComparisonOperator"],
                           "threshold":n["Threshold"], "unit":n["ThresholdType"],
                           "recipient_count":count, "recipient_inventory_complete":True})
    checks["actual_alert_configured"] = any(n["type"]=="ACTUAL" and n["comparison"]=="GREATER_THAN" and n["unit"]=="PERCENTAGE" and 0<n["threshold"]<=100 and n["recipient_count"] for n in configured)
    checks["forecast_alert_configured"] = any(n["type"]=="FORECASTED" and n["comparison"]=="GREATER_THAN" and n["unit"]=="PERCENTAGE" and 0<n["threshold"]<=100 and n["recipient_count"] for n in configured)
    filters=b.get("CostFilters") or {}
    checks["filter_scope_reviewed"]=not filters or filters=={"LinkedAccount":[account]}
    if b.get("FilterExpression") or b.get("Metrics"):
        checks["filter_scope_reviewed"]=False
    return {"status":"PASS" if all(checks.values()) else "REVIEW_REQUIRED",
            "scope":"linked account" if filters=={"LinkedAccount":[account]} else "unfiltered billing scope; organization coverage must be reviewed" if not filters else "custom filters require review",
            "budget_usd":limit if unit=="USD" and math.isfinite(limit) else None,
            "checks":{k:bool(v) for k,v in checks.items()}, "notifications":configured,
            "delivery_verified":False, "hard_spending_cap":False,
            "note":"Review budget filters and recipient confirmation separately; notification delivery and actual cost coverage are not verified."}
