#!/usr/bin/env python3
"""Read-only NOVA FinOps ECS worker. Publishes verified samples to Zabbix."""
from __future__ import annotations

import calendar
import datetime as dt
import json
import math
import os
import re
import socket
import statistics
import struct
import time

def number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError, OverflowError):
        return None

REGION = os.getenv("NOVA_FINOPS_REGION", "us-east-1")
ACCOUNT = os.getenv("NOVA_FINOPS_ACCOUNT_ID", "")


def primary_billing_view_arn(account_id):
    if not re.fullmatch(r"\d{12}", account_id or ""):
        raise ValueError("Cost Explorer billing account scope is missing or invalid")
    return f"arn:aws:billing::{account_id}:billingview/primary"
PROJECT = os.getenv("NOVA_FINOPS_PROJECT", "cloudstart")
ENVIRONMENT = os.getenv("NOVA_FINOPS_ENVIRONMENT", "dev")
PREFIX = os.getenv("NOVA_FINOPS_RESOURCE_PREFIX", "cloudstart-dev")
CLUSTER = os.getenv("NOVA_FINOPS_CLUSTER", PREFIX + "-cluster")
SERVICES = tuple(PREFIX + "-" + n for n in ("frontend", "backend", "monitoring"))
APP_DB = os.getenv("NOVA_FINOPS_APP_DB_ID", PREFIX + "-db")
MONITORING_DB = os.getenv("NOVA_FINOPS_MONITORING_DB_ID", PREFIX + "-monitoring-db")
CALCULATOR_ID = os.getenv("NOVA_FINOPS_CALCULATOR_ESTIMATE_ID", "").strip()
ANOMALY_MONITOR_ARN = os.getenv("NOVA_FINOPS_COST_ANOMALY_MONITOR_ARN", "").strip()
BUDGET_USD = number(os.getenv("NOVA_FINOPS_MONTHLY_BUDGET_USD", "0")) or 0.0
INTERVAL = max(300, min(3600, int(os.getenv("NOVA_FINOPS_COLLECTION_SECONDS", "900"))))
BILLING_INTERVAL = max(3600, int(os.getenv("NOVA_FINOPS_BILLING_SECONDS", "3600")))
SENDER_HOST = os.getenv("NOVA_FINOPS_ZABBIX_SENDER", "127.0.0.1")
LOCATION = "US East (N. Virginia)"
UTC = dt.timezone.utc

def safe_error_code(exc):
    # Only allow known service error identifiers; never log messages, ARNs or payloads.
    response = getattr(exc, "response", {})
    code = response.get("Error", {}).get("Code", "") if isinstance(response, dict) else ""
    if code in {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation",
                "ValidationException", "InvalidParameterException", "DataUnavailableException",
                "BillingViewHealthStatusException", "ResourceNotFoundException",
                "LimitExceededException", "ThrottlingException", "TooManyRequestsException",
                "InternalError", "InternalServerException", "RequestLimitExceeded"}:
        return code
    return type(exc).__name__


def as_date(value):
    return value.date() if isinstance(value, dt.datetime) else (
        value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value))
    )

def month_start(day):
    return day.replace(day=1)

def account_filter(account):
    return {"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": [account], "MatchOptions": ["EQUALS"]}}

def project_filter(account):
    return {"And": [
        account_filter(account),
        {"Tags": {"Key": "Project", "Values": [PROJECT], "MatchOptions": ["EQUALS"]}},
        {"Tags": {"Key": "Environment", "Values": [ENVIRONMENT], "MatchOptions": ["EQUALS"]}},
    ]}

def read_cost_rows(client, start, end, filter_expression, billing_view_arn=None):
    """Read Cost Explorer pages explicitly: GetCostAndUsage is not a boto3 paginator."""
    rows, estimated = [], {}
    token, seen_tokens = None, set()
    while True:
        request = {
            "BillingViewArn": billing_view_arn or primary_billing_view_arn(ACCOUNT),
            "TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()},
            "Granularity": "DAILY",
            "Metrics": ["UnblendedCost", "UsageQuantity"],
            "GroupBy": [
                {"Type": "DIMENSION", "Key": "SERVICE"},
                {"Type": "DIMENSION", "Key": "USAGE_TYPE"},
            ],
            "Filter": filter_expression,
        }
        if token:
            request["NextPageToken"] = token
        page = client.get_cost_and_usage(**request)
        for period in page.get("ResultsByTime", []):
            day = as_date(period["TimePeriod"]["Start"])
            estimated[day] = bool(period.get("Estimated", True))
            for group in period.get("Groups", []):
                keys = group.get("Keys", [])
                amount = number(group.get("Metrics", {}).get("UnblendedCost", {}).get("Amount"))
                quantity = group.get("Metrics", {}).get("UsageQuantity", {})
                if len(keys) == 2 and amount is not None:
                    rows.append({
                        "day": day, "service": str(keys[0]),
                        "usage": str(keys[1]), "amount": amount,
                        "quantity": number(quantity.get("Amount")), "unit": quantity.get("Unit"),
                    })
        token = page.get("NextPageToken")
        if not token:
            return rows, estimated
        if token in seen_tokens:
            raise RuntimeError("Cost Explorer pagination repeated a token")
        seen_tokens.add(token)

def monthly_start(today, months):
    index = today.year * 12 + today.month - 1 - months
    return dt.date(index // 12, index % 12 + 1, 1)


def cost_breakdown(client, start, end, dimensions, filter_expression, granularity="MONTHLY"):
    """Bounded read-only query; never publish incomplete paginated results."""
    request = {
        "BillingViewArn": primary_billing_view_arn(ACCOUNT),
        "TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()},
        "Granularity": granularity, "Metrics": ["UnblendedCost"],
        "GroupBy": [{"Type": "DIMENSION", "Key": k} for k in dimensions],
        "Filter": filter_expression,
    }
    rows, seen = [], set()
    for _ in range(12):
        page = client.get_cost_and_usage(**request)
        for period in page.get("ResultsByTime", []):
            date = as_date(period["TimePeriod"]["Start"])
            if not start <= date < end:
                raise ValueError("Unexpected period")
            for group in period.get("Groups", []):
                metric = group.get("Metrics", {}).get("UnblendedCost", {})
                amount = number(metric.get("Amount"))
                keys = group.get("Keys", [])
                if amount is None or metric.get("Unit") != "USD" or len(keys) != len(dimensions):
                    raise ValueError("Invalid billing group")
                rows.append({"period": date.isoformat(), "keys": [str(k) for k in keys],
                             "usd": amount, "estimated": bool(period.get("Estimated", True))})
                if len(rows) > 6000:
                    raise ValueError("Billing group limit")
        token = page.get("NextPageToken")
        if not token:
            return rows
        if token in seen:
            raise ValueError("Repeated billing token")
        seen.add(token)
        request["NextPageToken"] = token
    raise ValueError("Billing page limit")


def ptax_reference(today):
    """BCB closing USD sell rate, not the invoice conversion or live market FX."""
    import urllib.parse
    import urllib.request
    start = today - dt.timedelta(days=10)
    query = urllib.parse.urlencode({
        "@dataInicial": "'" + start.strftime("%m-%d-%Y") + "'",
        "@dataFinal": "'" + today.strftime("%m-%d-%Y") + "'",
        "$format": "json", "$top": "100",
    })
    url = ("https://olinda.bcb.gov.br/olinda/servico/PTAX/versao/v1/odata/"
           "CotacaoDolarPeriodo(dataInicial=@dataInicial,dataFinalCotacao=@dataFinal)?" + query)
    # Disallow redirects to arbitrary endpoints.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    with urllib.request.build_opener(NoRedirect()).open(url, timeout=10) as response:
        payload = response.read(100001)
    if len(payload) > 100000:
        raise ValueError("FX payload limit")
    candidates = []
    for row in json.loads(payload).get("value", []):
        day = as_date(str(row["dataHoraCotacao"])[:10])
        rate = number(row.get("cotacaoVenda"))
        if start <= day <= today and rate is not None and rate > 0:
            candidates.append((day, rate))
    if not candidates:
        return None
    day, rate = max(candidates)
    return {"date": day.isoformat(), "brl_per_usd": rate, "source": "BCB PTAX venda"}


def extended_billing(client, today):
    """Daily account/project history and independent billing dimensions."""
    end = today + dt.timedelta(days=1)
    result = {"timestamp": int(dt.datetime.now(UTC).timestamp()), "sections": {}, "fx": None}
    queries = (
        ("account_monthly", monthly_start(today, 12), ["SERVICE"], account_filter(ACCOUNT)),
        ("project_monthly", monthly_start(today, 12), ["SERVICE"], project_filter(ACCOUNT)),
        ("account_regions", month_start(today), ["REGION", "SERVICE"], account_filter(ACCOUNT)),
        ("account_commitments", month_start(today), ["RECORD_TYPE", "SERVICE"], account_filter(ACCOUNT)),
        ("account_purchase_type", month_start(today), ["PURCHASE_TYPE", "SERVICE"], account_filter(ACCOUNT)),
    )
    for name, start, dims, scope in queries:
        try:
            rows = cost_breakdown(client, start, end, dims, scope)
            result["sections"][name] = {"status": "available" if rows else "no_rows",
                                         "dimensions": dims, "rows": rows}
        except Exception as exc:
            result["sections"][name] = {"status": "unavailable", "dimensions": dims, "rows": []}
            print("NOVA FinOps extended " + name + ": " + safe_error_code(exc), flush=True)
    try:
        result["fx"] = ptax_reference(today)
    except Exception as exc:
        print("NOVA FinOps PTAX unavailable: " + type(exc).__name__, flush=True)
    return result


def compute_scenarios(usage, rates):
    """Fargate provisioned capacity scenarios, not total stack costs."""
    if not usage or len(usage.get("services", {})) != 3:
        return []
    specs = {}
    for label in ("frontend", "backend", "monitoring"):
        svc = usage["services"].get(PREFIX + "-" + label)
        if not svc:
            return []
        definition = usage.get("definitions", {}).get(svc.get("taskDefinition"), {})
        arch = definition.get("runtimePlatform", {}).get("cpuArchitecture", "X86_64").lower()
        cpu, mem = number(definition.get("cpu")), number(definition.get("memory"))
        vcpu, gib = rates.get("fargate_" + arch + "_vcpu"), rates.get("fargate_" + arch + "_gib")
        count = number(svc.get("runningCount"))
        if any(v is None or v < 0 for v in (cpu, mem, vcpu, gib, count)):
            return []
        specs[label] = (count, cpu / 1024 * vcpu + mem / 1024 * gib)
    base = sum(count * rate for count, rate in specs.values())
    scenarios = []
    for label, front, back, mon, hours in (
        ("Capacidade observada", specs["frontend"][0], specs["backend"][0], specs["monitoring"][0], 730),
        ("2+2 tasks (referência)", 2, 2, specs["monitoring"][0], 730),
        ("6+6 tasks (referência)", 6, 6, specs["monitoring"][0], 730),
        ("Pausa de 8h/dia (Fargate apenas)", specs["frontend"][0], specs["backend"][0], specs["monitoring"][0], 730 * 2 / 3),
    ):
        hourly = front * specs["frontend"][1] + back * specs["backend"][1] + mon * specs["monitoring"][1]
        scenarios.append({"name": label, "frontend": front, "backend": back, "monitoring": mon,
                          "hours": hours, "usd_per_hour": hourly, "usd": hourly * hours,
                          "difference_usd": hourly * hours - base * 730})
    return scenarios


def forecast_month(mtd, daily, estimated, today):
    complete = sorted(d for d, is_estimated in estimated.items()
                      if d < today and not is_estimated)[-7:]
    if len(complete) < 3:
        return None
    average = statistics.fmean(daily.get(d, 0.0) for d in complete)
    remaining = calendar.monthrange(today.year, today.month)[1] - today.day
    result = mtd + average * max(0, remaining)
    return result if math.isfinite(result) and result >= 0 else None

def native_cost_forecast(client, account_id, account_actual_mtd, today):
    """Use the native Cost Explorer forecast for account scope, never tag scope."""

    first_next_month = (today.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    response = client.get_cost_forecast(
        BillingViewArn=primary_billing_view_arn(account_id),
        TimePeriod={"Start": today.isoformat(), "End": first_next_month.isoformat()},
        Granularity="DAILY",
        Metric="UNBLENDED_COST",
        PredictionIntervalLevel=85,
        Filter=account_filter(account_id),
    )
    future = [
        row for row in response.get("ForecastResultsByTime", [])
        if as_date(row["TimePeriod"]["Start"]) > today
    ]
    if not future:
        return {}
    means = [number(row.get("MeanValue")) for row in future]
    means = [value for value in means if value is not None]
    if not means:
        return {}
    result = {"nova.d28.account_forecast_month_usd": account_actual_mtd + sum(means)}
    lower = [number(row.get("PredictionIntervalLowerBound")) for row in future]
    upper = [number(row.get("PredictionIntervalUpperBound")) for row in future]
    if all(value is not None for value in lower):
        result["nova.d28.account_forecast_month_p85_lower_usd"] = account_actual_mtd + sum(lower)
    if all(value is not None for value in upper):
        result["nova.d28.account_forecast_month_p85_upper_usd"] = account_actual_mtd + sum(upper)
    return result


def cost_anomaly_count(client, monitor_arn, today):
    """Read anomalies for an already existing monitor; never create a monitor."""
    start = month_start(today)
    paginator = client.get_paginator("get_anomalies")
    count = 0
    for page in paginator.paginate(
        MonitorArn=monitor_arn,
        DateInterval={"StartDate": start.isoformat(), "EndDate": today.isoformat()},
        PaginationConfig={"PageSize": 100},
    ):
        count += len(page.get("Anomalies", []))
    return count


def summarize_costs(account_rows, account_days, project_rows, project_days, today, budget=0.0):
    metrics = {}
    start = month_start(today)
    account_mtd = sum(r["amount"] for r in account_rows if start <= r["day"] <= today)
    if account_days:
        metrics["nova.d28.account_cost_month_usd"] = account_mtd

    # Empty tagged scope can mean tags are not activated. Never turn it into $0.
    if not project_rows:
        return metrics

    daily = {d: 0.0 for d in project_days}
    by_service, nat = {}, []
    for row in project_rows:
        if start <= row["day"] <= today:
            daily[row["day"]] = daily.get(row["day"], 0.0) + row["amount"]
            service, usage = row["service"].lower(), row["usage"].lower()
            by_service[service] = by_service.get(service, 0.0) + row["amount"]
            if "natgateway" in usage or "nat-gateway" in usage:
                nat.append(row["amount"])

    mtd = sum(v for d, v in daily.items() if start <= d <= today)
    yesterday = today - dt.timedelta(days=1)
    if yesterday in project_days:
        metrics["nova.d28.cost_daily_usd"] = daily.get(yesterday, 0.0)
    metrics["nova.d28.cost_month_usd"] = mtd
    # Keep a local projection as a fallback when Cost Explorer forecast history
    # is not yet sufficient. The hourly refresh prefers AWS's own forecast.
    projection = forecast_month(mtd, daily, project_days, today)
    if projection is not None:
        metrics["nova.d28.forecast_month_usd"] = projection
    if budget > 0:
        metrics["nova.d28.budget_used_pct"] = 100.0 * mtd / budget
    if account_days and account_mtd > 0:
        metrics["nova.d28.tag_coverage_pct"] = min(100.0, max(0.0, 100.0 * mtd / account_mtd))

    def service_cost(predicate):
        values = [amount for service, amount in by_service.items() if predicate(service)]
        return sum(values) if values else None

    for key, predicate in (
        ("nova.d29.rds_cost_usd", lambda s: "relational database service" in s),
        ("nova.d29.alb_cost_usd", lambda s: "elastic load balancing" in s),
        ("nova.d29.ecr_cost_usd", lambda s: "elastic container registry" in s),
        # Cost Explorer reports CloudWatch as an aggregate, not Logs-only.
        ("nova.d29.cloudwatch_cost_usd", lambda s: "amazon cloudwatch" in s),
    ):
        amount = service_cost(predicate)
        if amount is not None:
            metrics[key] = amount
    if nat:
        metrics["nova.d29.nat_cost_usd"] = sum(nat)

    complete = [d for d, est in project_days.items() if d < today and not est]
    if complete:
        metrics["nova.d28.billing_lag_days"] = max(0, ((today - dt.timedelta(days=1))-max(complete)).days)
    return metrics


def usage_detail(service, kind, group):
    usable = group["quantity_complete"] and len(group["units"]) == 1
    quantity = group["quantity"] if usable else None
    unit = next(iter(group["units"])) if usable else None
    return {"service": service, "usage_type": kind, "usd": group["usd"],
            "quantity": quantity, "unit": unit,
            "effective_usd_per_unit": group["usd"] / quantity if quantity and quantity > 0 else None}


def billing_report(account_rows, account_days, project_rows, project_days, now, metrics):
    """Explicit billing aggregates for private exports; no raw logs or identifiers."""
    def scope(rows, days, available):
        daily, usage = {}, {}
        if available:
            for day in days:
                daily[day.isoformat()] = 0.0
            for row in rows:
                day = row["day"].isoformat()
                daily[day] = daily.get(day, 0.0) + row["amount"]
                key = (row["service"], row["usage"])
                group = usage.setdefault(key, {"usd": 0.0, "quantity": 0.0, "units": set(), "quantity_complete": True})
                group["usd"] += row["amount"]
                qty, unit = row.get("quantity"), row.get("unit")
                if qty is None or not isinstance(unit, str) or not unit or unit.lower() in ("n/a", "none"):
                    group["quantity_complete"] = False
                else:
                    group["quantity"] += qty
                    group["units"].add(unit)
        return {
            "available": available,
            "total_usd": math.fsum(daily.values()) if available else None,
            "days": [{"date": day, "usd": value,
                      "estimated": days.get(as_date(day), True)}
                     for day, value in sorted(daily.items())],
            "usage": [usage_detail(service, kind, group)
                      for (service, kind), group in sorted(usage.items())],
        }
    return {
        "event": "nova_finops_billing_report", "version": 1,
        "timestamp": int(now.timestamp()), "currency": "USD",
        "period_start": month_start(now.date()).isoformat(),
        "period_end_exclusive": (now.date() + dt.timedelta(days=1)).isoformat(),
        "account": scope(account_rows, account_days, bool(account_days)),
        "project": scope(project_rows, project_days, bool(project_rows)),
        "metrics": {key: value for key, value in metrics.items()
                    if key.startswith(("nova.d28.", "nova.d29."))},
    }


def log_usage(cw, now):
    """Observe aligned closed 15-minute windows, delayed five minutes for ingestion.
    IncomingBytes is telemetry, not the amount billed by CloudWatch Logs.
    No GetLogEvents, FilterLogEvents or Logs Insights calls from the task.
    """
    period = 900
    end = dt.datetime.fromtimestamp(
        (int(now.timestamp()) - 300) // period * period, UTC)
    start = end - dt.timedelta(seconds=period)
    groups = ("frontend", "backend", "monitoring", "db-bootstrap", "db-migration", "finops")
    result = []
    for component in groups:
        row = {"component": component, "incoming_bytes": None, "incoming_events": None}
        for metric, field in (("IncomingBytes", "incoming_bytes"), ("IncomingLogEvents", "incoming_events")):
            try:
                response = cw.get_metric_statistics(
                    Namespace="AWS/Logs", MetricName=metric,
                    Dimensions=[{"Name": "LogGroupName", "Value": "/ecs/" + PREFIX + "/" + component}],
                    StartTime=start, EndTime=end, Period=period, Statistics=["Sum"])
                values = [number(p.get("Sum")) for p in response.get("Datapoints", [])
                          if p.get("Timestamp") == start]
                if len(values) == 1 and values[0] is not None and values[0] >= 0:
                    row[field] = values[0]
            except Exception:
                # Missing permissions, no traffic and delayed data remain unknown.
                pass
        result.append(row)
    return {"start": start.isoformat(), "end": end.isoformat(), "groups": result}


def persist_report(s3, report):
    """Store private aggregates in two fixed SSE-KMS objects, never in logs."""
    keys = {"nova_finops_billing_report": "finops/latest-billing.json",
            "nova_finops_operational_report": "finops/latest-operational.json"}
    try:
        key = keys[report["event"]]
        payload = json.dumps(report, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(payload) > 2_000_000:
            raise ValueError("Report size limit")
        s3.put_object(
            Bucket=os.environ["NOVA_FINOPS_REPORT_BUCKET"], Key=key,
            ExpectedBucketOwner=ACCOUNT, Body=payload,
            ContentType="application/json", ServerSideEncryption="aws:kms",
            SSEKMSKeyId=os.environ["NOVA_FINOPS_REPORT_KMS_ARN"],
        )
        return True
    except Exception:
        # No exception details, financial data, resource identifiers or raw payload.
        print('{"event":"nova_finops_report_storage","status":"unavailable"}', flush=True)
        return False


def publish_live_report(s3, billing, operational, now):
    """Publish only sanitized aggregates; renderer is verified by the ECS loader."""
    try:
        from ecs_report import render_live
        payload = render_live({
            "generated_at": now.isoformat(), "billing": billing,
            "operational": operational, "currency": "USD",
        }, INTERVAL).encode("utf-8")
        if len(payload) > 4_000_000:
            raise ValueError("Live report size limit")
        s3.put_object(
            Bucket=os.environ["NOVA_FINOPS_REPORT_BUCKET"], Key="finops/live-report.html",
            ExpectedBucketOwner=ACCOUNT, Body=payload,
            ContentType="text/html; charset=utf-8", ContentDisposition="inline",
            CacheControl="private, no-store, max-age=0",
            ServerSideEncryption="aws:kms", SSEKMSKeyId=os.environ["NOVA_FINOPS_REPORT_KMS_ARN"],
        )
        print('{"event":"nova_finops_live_report","status":"ok"}', flush=True)
        return True
    except Exception:
        print('{"event":"nova_finops_live_report","status":"unavailable"}', flush=True)
        return False


def price_products(client, service_code, attributes):
    filters = [{"Type":"TERM_MATCH","Field":k,"Value":str(v)}
               for k,v in {"location":LOCATION,**attributes}.items()]
    token, products = None, []
    for _ in range(4):
        args = {"ServiceCode":service_code,"Filters":filters,
                "FormatVersion":"aws_v1","MaxResults":25}
        if token:
            args["NextToken"] = token
        page = client.get_products(**args)
        for raw in page.get("PriceList", []):
            if isinstance(raw, str):
                try:
                    products.append(json.loads(raw))
                except json.JSONDecodeError:
                    pass
        token = page.get("NextToken")
        if not token:
            return products
    raise RuntimeError("Pricing result pagination limit")

def unique_rate(client, code, attributes, units):
    units = {unit.casefold() for unit in units}
    matches = set()
    for product in price_products(client, code, attributes):
        try:
            sku = product["product"]["sku"]
            for term in product["terms"]["OnDemand"].values():
                for dim in term["priceDimensions"].values():
                    begin = str(dim.get("beginRange", "0"))
                    end = str(dim.get("endRange", "Inf")).lower()
                    unit = str(dim.get("unit", "")).casefold()
                    amount = number(dim.get("pricePerUnit", {}).get("USD"))
                    if begin in ("0","0.0","0.000000") and end in ("inf","infinity") and unit in units and amount is not None and amount >= 0:
                        matches.add((sku, amount, unit))
        except (KeyError, TypeError):
            continue
    return next(iter(matches))[1] if len(matches) == 1 else None

def first_tier_rate(client, code, attributes, units):
    units = {unit.casefold() for unit in units}
    matches = set()
    for product in price_products(client, code, attributes):
        try:
            sku = product["product"]["sku"]
            for term in product["terms"]["OnDemand"].values():
                for dim in term["priceDimensions"].values():
                    amount = number(dim.get("pricePerUnit", {}).get("USD"))
                    begin = number(dim.get("beginRange"))
                    unit = str(dim.get("unit", "")).casefold()
                    if begin == 0 and unit in units and amount is not None and amount >= 0:
                        matches.add((sku, amount, unit))
        except (KeyError, TypeError):
            continue
    return next(iter(matches))[1] if len(matches) == 1 else None


def refresh_rates(pricing, rds_records, architectures):
    rates = {}
    for arch in sorted(set(architectures) or {"X86_64"}):
        prefix = "USE1-Fargate-" + ("ARM-" if arch == "ARM64" else "")
        rates["fargate_"+arch.lower()+"_vcpu"] = unique_rate(
            pricing,"AmazonECS",{"usagetype":prefix+"vCPU-Hours:perCPU"},
            {"Hrs","Hours","Hour","vCPU-Hrs","vCPU-Hours"})
        rates["fargate_"+arch.lower()+"_gib"] = unique_rate(
            pricing,"AmazonECS",{"usagetype":prefix+"GB-Hours"},
            {"Hrs","Hours","Hour","GB-Hrs","GB-Hours"})
    # Ingestion has volume tiers; expose the first public rate as a reference
    # only when one exact SKU/first tier is confirmed. Do not treat it as billed.
    rates["logs_standard_first_tier_usd_per_gb"] = first_tier_rate(
        pricing, "AmazonCloudWatch", {"usagetype": "USE1-DataProcessing-Bytes"}, {"GB", "Gigabytes"})
    rates["nat_hour"] = unique_rate(pricing,"AmazonEC2",{"usagetype":"USE1-NatGateway-Hours"},{"Hrs","Hours","Hour"})
    rates["alb_hour"] = unique_rate(pricing,"AWSELB",
        {"usagetype":"USE1-LoadBalancerUsage","operation":"LoadBalancing:Application"},{"Hrs","Hours","Hour"})
    for record in rds_records:
        ident = record["DBInstanceIdentifier"]
        rates["rds_"+ident] = unique_rate(pricing,"AmazonRDS",{
            "usagetype": "USE1-" + ("Multi-AZUsage:" if record.get("MultiAZ") else "InstanceUsage:") + record.get("DBInstanceClass", ""),
            "instanceType":record.get("DBInstanceClass",""),
            "databaseEngine":"PostgreSQL",
            "deploymentOption":"Multi-AZ" if record.get("MultiAZ") else "Single-AZ",
        },{"Hrs","Hours","Hour"})
    return rates

def collect_ecs_usage(ecs, cluster, service_names, now):
    services, definitions, architectures = {}, {}, set()
    vcpu_hours = gib_hours = 0.0
    usage_by_architecture = {}
    observed_tasks = []
    complete_inventory = True
    for name in service_names:
        response = ecs.describe_services(cluster=cluster,services=[name])
        if response.get("failures") or len(response.get("services", [])) != 1:
            raise RuntimeError("ECS service inventory is incomplete")
        service = response["services"][0]
        services[name] = service
        arns, token, seen_tokens = [], None, set()
        while True:
            request = dict(cluster=cluster, serviceName=name,
                           desiredStatus="RUNNING", maxResults=100)
            if token:
                request["nextToken"] = token
            page = ecs.list_tasks(**request)
            arns.extend(page.get("taskArns", []))
            token = page.get("nextToken")
            if not token:
                break
            if token in seen_tokens:
                raise RuntimeError("ECS task pagination repeated a token")
            seen_tokens.add(token)
        arns = list(dict.fromkeys(arns))
        service_running = 0
        for pos in range(0,len(arns),100):
            response = ecs.describe_tasks(cluster=cluster,tasks=arns[pos:pos+100])
            if response.get("failures"):
                raise RuntimeError("ECS task inventory is incomplete")
            for task in response.get("tasks", []):
                if task.get("lastStatus") != "RUNNING":
                    continue
                observed_tasks.append(task)
                service_running += 1
                arn = task["taskDefinitionArn"]
                if arn not in definitions:
                    definitions[arn] = ecs.describe_task_definition(taskDefinition=arn)["taskDefinition"]
                definition = definitions[arn]
                cpu, memory = number(definition.get("cpu")), number(definition.get("memory"))
                if cpu is None or memory is None:
                    raise RuntimeError("ECS task resource allocation missing")
                arch = definition.get("runtimePlatform",{}).get("cpuArchitecture","X86_64")
                architectures.add(arch)
                started = task.get("startedAt")
                if started is None:
                    raise RuntimeError("ECS running task start timestamp missing")
                seconds = min(INTERVAL,max(0,(now-started.astimezone(UTC)).total_seconds()))
                task_vcpu_hours = (cpu/1024.0)*(seconds/3600.0)
                task_gib_hours = (memory/1024.0)*(seconds/3600.0)
                vcpu_hours += task_vcpu_hours
                gib_hours += task_gib_hours
                arch_usage = usage_by_architecture.setdefault(
                    arch, {"vcpu_hours":0.0,"gib_hours":0.0}
                )
                arch_usage["vcpu_hours"] += task_vcpu_hours
                arch_usage["gib_hours"] += task_gib_hours
        if number(service.get("runningCount")) != service_running:
            complete_inventory = False
    if not complete_inventory:
        raise RuntimeError("ECS running task count changed during inventory")
    operational = {}
    if complete_inventory and all(t.get("healthStatus") in ("HEALTHY", "UNHEALTHY") for t in observed_tasks):
        operational["nova.d03.healthy_tasks"] = sum(t["healthStatus"] == "HEALTHY" for t in observed_tasks)
    if complete_inventory and observed_tasks:
        starts = [(t["startedAt"]-t["createdAt"]).total_seconds()
                  for t in observed_tasks if t.get("startedAt") and t.get("createdAt")]
        if len(starts) == len(observed_tasks) and all(v >= 0 for v in starts):
            operational["nova.d03.task_start_seconds"] = statistics.fmean(starts)
    deployments = [s.get("deployments") for s in services.values()]
    if deployments and all(ds and all(d.get("rolloutState") in ("COMPLETED", "IN_PROGRESS", "FAILED")
                                      for d in ds) for ds in deployments):
        operational["nova.d03.deployment_failures"] = sum(d["rolloutState"] == "FAILED" for ds in deployments for d in ds)
    return {"services":services,"definitions":definitions,"architectures":architectures,
            "vcpu_hours":vcpu_hours,"gib_hours":gib_hours,
            "usage_by_architecture":usage_by_architecture,"operational":operational}


def fargate_cycle_cost(usage_by_architecture, rates):
    """Estimate this sample interval only; reject mixed/unpriced architectures."""
    if len(usage_by_architecture) != 1:
        return None
    architecture, usage = next(iter(usage_by_architecture.items()))
    prefix = "fargate_" + architecture.lower()
    vcpu_rate = rates.get(prefix + "_vcpu")
    gib_rate = rates.get(prefix + "_gib")
    vcpu_hours = number(usage.get("vcpu_hours"))
    gib_hours = number(usage.get("gib_hours"))
    if any(value is None for value in (vcpu_rate, gib_rate, vcpu_hours, gib_hours)):
        return None
    estimate = vcpu_hours * vcpu_rate + gib_hours * gib_rate
    return estimate if math.isfinite(estimate) and estimate >= 0 else None

def cw_average(cw, metric, cluster, service, now):
    response = cw.get_metric_statistics(
        Namespace="AWS/ECS",MetricName=metric,
        Dimensions=[{"Name":"ClusterName","Value":cluster},{"Name":"ServiceName","Value":service}],
        StartTime=now-dt.timedelta(hours=1),EndTime=now,Period=300,Statistics=["Average"])
    values = [number(p.get("Average")) for p in response.get("Datapoints",[])]
    values = [v for v in values if v is not None]
    return statistics.fmean(values) if values else None

def capacity_recommendations(clients, usage, rates, cluster, now):
    idle = savings = observed = priced_observations = 0
    for name in (cluster.replace("-cluster","-frontend"),cluster.replace("-cluster","-backend")):
        service = usage["services"].get(name)
        if not service:
            continue
        targets = clients["autoscaling"].describe_scalable_targets(
            ServiceNamespace="ecs",ResourceIds=["service/"+cluster+"/"+name],
            ScalableDimension="ecs:service:DesiredCount").get("ScalableTargets",[])
        if len(targets) != 1:
            continue
        definition = usage["definitions"].get(service.get("taskDefinition"))
        if not definition:
            continue
        cpu = cw_average(clients["cloudwatch"],"CPUUtilization",cluster,name,now)
        memory = cw_average(clients["cloudwatch"],"MemoryUtilization",cluster,name,now)
        if cpu is None or memory is None:
            continue
        observed += 1
        arch = definition.get("runtimePlatform",{}).get("cpuArchitecture","X86_64").lower()
        vcpu,gib = rates.get("fargate_"+arch+"_vcpu"),rates.get("fargate_"+arch+"_gib")
        task_cpu,task_mem = number(definition.get("cpu")),number(definition.get("memory"))
        has_price = all(v is not None for v in (vcpu,gib,task_cpu,task_mem))
        if has_price:
            priced_observations += 1
        reducible = max(0,int(service.get("runningCount",0))-int(targets[0]["MinCapacity"]))
        if reducible <= 0 or cpu >= 5.0 or memory >= 10.0:
            continue
        idle += reducible
        if has_price:
            savings += reducible*730.0*(task_cpu/1024.0*vcpu+task_mem/1024.0*gib)
    # Only show the candidate count with comparable frontend/backend samples.
    # Only show a dollar estimate if public rates resolved for both services.
    return (idle, savings if priced_observations == 2 else None) if observed == 2 else (None,None)

def calculator_estimate(client, identifier):
    if not identifier:
        return None
    if not re.fullmatch(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}",identifier):
        raise ValueError("Pricing Calculator estimate ID must be a UUID")
    result = client.get_workload_estimate(identifier=identifier)
    amount = number(result.get("totalCost"))
    return amount if result.get("status")=="VALID" and result.get("costCurrency")=="USD" and amount is not None else None

def metric_rows(metrics, clock):
    rows = []
    for key,value in metrics.items():
        amount = number(value)
        match = re.fullmatch(r"nova\.d(01|03|28|29|30)\.([a-z0-9_]+)",key)
        cross_dashboard = {"nova.d01.cost_month_usd", "nova.d03.healthy_tasks",
                           "nova.d03.deployment_failures", "nova.d03.task_start_seconds"}
        control = {"nova.finops.ecs_ok", "nova.finops.billing_account_ok", "nova.finops.billing_project_ok"}
        host = None
        if key in control:
            host = "NOVA-Collector"
        elif match and (match.group(1) in ("28", "29", "30") or key in cross_dashboard):
            host = "NOVA-D"+match.group(1)
        if amount is not None and host:
            rows.append({"host":host,"key":key,"value":str(amount),"clock":int(clock)})
    return rows

def recv_exact(sock,length):
    data=bytearray()
    while len(data)<length:
        chunk=sock.recv(length-len(data))
        if not chunk:
            raise OSError("Zabbix sender disconnected")
        data.extend(chunk)
    return bytes(data)

def send_zabbix(rows):
    for pos in range(0,len(rows),200):
        batch=rows[pos:pos+200]
        payload=json.dumps({"request":"sender data","data":batch}).encode()
        with socket.create_connection((SENDER_HOST,10051),timeout=12) as sock:
            sock.sendall(b"ZBXD\x01"+struct.pack("<Q",len(payload))+payload)
            header=recv_exact(sock,13)
            if header[:5]!=b"ZBXD\x01":
                raise OSError("Invalid Zabbix sender response")
            length=struct.unpack("<Q",header[5:])[0]
            if length>65536:
                raise OSError("Oversized Zabbix sender response")
            result=json.loads(recv_exact(sock,length))
        match=re.search(r"processed:\s*(\d+);\s*failed:\s*(\d+);\s*total:\s*(\d+)",result.get("info",""))
        if result.get("response")!="success" or not match or tuple(map(int,match.groups()))!=(len(batch),0,len(batch)):
            raise RuntimeError("Zabbix did not acknowledge all FinOps samples")

def clients():
    import boto3
    from botocore.config import Config
    config = Config(
        retries={"max_attempts": 5, "mode": "standard"},
        connect_timeout=5,
        read_timeout=40,
    )
    return {
        "s3": boto3.client("s3", region_name=REGION, config=config),
        "ce": boto3.client("ce", region_name="us-east-1", config=config),
        "pricing": boto3.client("pricing", region_name="us-east-1", config=config),
        "calculator": boto3.client("bcm-pricing-calculator", region_name="us-east-1", config=config),
        "ecs": boto3.client("ecs", region_name=REGION, config=config),
        "rds": boto3.client("rds", region_name=REGION, config=config),
        "cloudwatch": boto3.client("cloudwatch", region_name=REGION, config=config),
        "autoscaling": boto3.client("application-autoscaling", region_name=REGION, config=config),
    }

def cycle(api,state,now):
    metrics,clock={},int(now.timestamp())
    # This heartbeat means the loop is alive; acceptance separately requires
    # a successful Zabbix batch containing real numeric samples.
    with open("/tmp/nova-finops-ready.new","w",encoding="ascii") as heartbeat:
        heartbeat.write(str(clock))
    os.replace("/tmp/nova-finops-ready.new","/tmp/nova-finops-ready")
    # Never republish a previous inventory as a new observation after a failure.
    state["usage"] = {}
    try:
        usage=collect_ecs_usage(api["ecs"],CLUSTER,SERVICES,now)
        metrics["nova.d29.fargate_vcpu_hours"]=usage["vcpu_hours"]
        metrics["nova.d29.fargate_gib_hours"]=usage["gib_hours"]
        metrics.update(usage.get("operational", {}))
        state["usage"]=usage
        metrics["nova.finops.ecs_ok"]=1
    except Exception as exc:
        metrics["nova.finops.ecs_ok"]=0
        print("NOVA FinOps ECS unavailable: "+type(exc).__name__,flush=True)

    if clock-state["billing_at"]>=BILLING_INTERVAL:
        # Advance the hourly limiter even on API errors. A broken tag filter or
        # billing permission must not trigger a Cost Explorer request every 15m.
        state["billing_at"]=clock
        today=now.date()
        start,end=month_start(today),today+dt.timedelta(days=1)
        account_rows,account_days=[],{}
        project_rows,project_days=[],{}
        try:
            account_rows,account_days=read_cost_rows(api["ce"],start,end,account_filter(ACCOUNT))
            account_mtd=sum(row["amount"] for row in account_rows if start<=row["day"]<=today)
            if account_days:
                metrics["nova.d28.account_cost_month_usd"]=account_mtd
        except Exception as exc:
            print("NOVA FinOps account billing unavailable: "+safe_error_code(exc),flush=True)
        try:
            project_rows,project_days=read_cost_rows(api["ce"],start,end,project_filter(ACCOUNT))
            metrics.update(summarize_costs(account_rows,account_days,project_rows,project_days,today,BUDGET_USD))
        except Exception as exc:
            print("NOVA FinOps tagged project billing unavailable: "+safe_error_code(exc),flush=True)
        if CALCULATOR_ID:
            try:
                estimate=calculator_estimate(api['calculator'],CALCULATOR_ID)
                if estimate is not None:
                    metrics["nova.d28.calculator_estimate_usd"]=estimate
            except Exception as exc:
                print("NOVA FinOps Calculator unavailable: "+type(exc).__name__,flush=True)
        if account_days:
            account_actual_mtd=sum(
                row["amount"] for row in account_rows
                if start <= row["day"] <= today
            )
            try:
                metrics.update(native_cost_forecast(
                    api["ce"], ACCOUNT, account_actual_mtd, today
                ))
            except Exception as exc:
                print("NOVA FinOps account forecast unavailable: "+safe_error_code(exc),flush=True)
        if ANOMALY_MONITOR_ARN:
            try:
                metrics["nova.d28.cost_anomalies"]=cost_anomaly_count(
                    api["ce"], ANOMALY_MONITOR_ARN, today
                )
            except Exception as exc:
                print("NOVA FinOps anomaly query unavailable: "+type(exc).__name__,flush=True)
        metrics["nova.finops.billing_account_ok"]=int("nova.d28.account_cost_month_usd" in metrics)
        metrics["nova.finops.billing_project_ok"]=int("nova.d28.cost_month_usd" in metrics)
        if "nova.d28.cost_month_usd" in metrics:
            metrics["nova.d01.cost_month_usd"]=metrics["nova.d28.cost_month_usd"]
        if "s3" in api:
            state["live_billing"] = billing_report(account_rows, account_days, project_rows, project_days, now, metrics)
            if clock - state.get("extended_at", 0) >= 86400:
                state["extended_at"] = clock
                state["extended"] = extended_billing(api["ce"], today)
            state["live_billing"]["extended"] = state.get("extended")
            persist_report(api["s3"], state["live_billing"])
        print(json.dumps({"event":"nova_finops_billing_refresh",
                          "account_groups":len(account_rows),
                          "project_groups":len(project_rows),
                          "account_scope":"available" if account_days else "unavailable",
                          "project_scope":"available" if project_rows else "untagged_or_unavailable",
                          "account_forecast_source":"cost_explorer" if "nova.d28.account_forecast_month_usd" in metrics else "unavailable",
                          "project_forecast_source":"rolling_estimate" if "nova.d28.forecast_month_usd" in metrics else "unavailable",
                          "timestamp":clock}),flush=True)

    if clock-state["pricing_at"]>=86400:
        try:
            records=[]
            for ident in (APP_DB,MONITORING_DB):
                records.extend(api["rds"].describe_db_instances(DBInstanceIdentifier=ident).get("DBInstances",[]))
            architectures=state.get("usage",{}).get("architectures",{"X86_64"})
            state["rates"]=refresh_rates(api["pricing"],records,architectures)
            state["rds_records"]={r["DBInstanceIdentifier"]:r for r in records}
            state["pricing_at"]=clock
            print(json.dumps({"event":"nova_finops_price_refresh",
                              "available_rates":sum(v is not None for v in state["rates"].values()),
                              "rate_count":len(state["rates"]),"timestamp":clock}),flush=True)
        except Exception as exc:
            print("NOVA FinOps Pricing unavailable: "+safe_error_code(exc),flush=True)

    rates,usage=state.get("rates",{}),state.get("usage",{})
    if rates and usage:
        fargate_estimate = fargate_cycle_cost(
            usage.get("usage_by_architecture", {}), rates
        )
        if fargate_estimate is not None:
            metrics["nova.d29.fargate_cost_estimated_usd"] = fargate_estimate
    if rates:
        metrics["nova.d30.pricing_age_seconds"]=max(0,clock-state["pricing_at"])
        monitoring=usage.get("services",{}).get(PREFIX+"-monitoring")
        definition=usage.get("definitions",{}).get((monitoring or {}).get("taskDefinition"))
        db_rate=rates.get("rds_"+MONITORING_DB)
        if definition and db_rate is not None:
            arch=definition.get("runtimePlatform",{}).get("cpuArchitecture","X86_64").lower()
            vcpu,gib=rates.get("fargate_"+arch+"_vcpu"),rates.get("fargate_"+arch+"_gib")
            cpu,memory=number(definition.get("cpu")),number(definition.get("memory"))
            if all(v is not None for v in (vcpu,gib,cpu,memory)):
                metrics["nova.d30.monitoring_cost_usd"]=(cpu/1024.0*vcpu+memory/1024.0*gib+db_rate)*730.0
        try:
            idle,savings=capacity_recommendations(api,usage,rates,CLUSTER,now)
            if idle is not None:
                metrics["nova.d30.idle_tasks"]=idle
                metrics["nova.d30.estimated_savings_usd"]=savings
        except Exception as exc:
            print("NOVA FinOps capacity analysis unavailable: "+type(exc).__name__,flush=True)

    # Export separate operational observations; never add estimates to billed totals.
    if "cloudwatch" in api and "s3" in api:
        observed_logs = log_usage(api["cloudwatch"], now)
        reference_rate = rates.get("logs_standard_first_tier_usd_per_gb")
        for log_group in observed_logs["groups"]:
            volume = log_group["incoming_bytes"]
            # Decimal GB is a stated scenario convention; actual AWS billing can differ.
            log_group["illustrative_ingestion_usd"] = (
                volume / 1_000_000_000 * reference_rate
                if volume is not None and reference_rate is not None else None
            )
        operational = {
            "event": "nova_finops_operational_report", "version": 1,
            "timestamp": clock, "currency": "USD",
            "logs": observed_logs,
            "pricing_timestamp": state["pricing_at"] or None,
            "rates": {k: v for k, v in rates.items() if not k.startswith("rds_")},
            "scenarios": compute_scenarios(usage, rates),
            "rds_rates": [{"component": label, "usd_per_hour": rates.get("rds_" + ident)}
                          for label, ident in (("application", APP_DB), ("monitoring", MONITORING_DB))],
            "ecs": [{"component": label,
                     "running": (usage.get("services", {}).get(PREFIX + "-" + label) or {}).get("runningCount"),
                     "desired": (usage.get("services", {}).get(PREFIX + "-" + label) or {}).get("desiredCount")}
                    for label in ("frontend", "backend", "monitoring")],
            "metrics": {k: v for k, v in metrics.items() if k.startswith(("nova.d29.", "nova.d30."))},
        }
        persist_report(api["s3"], operational)
        if os.getenv("NOVA_FINOPS_RENDERER_KEY"):
            publish_live_report(api["s3"], state.get("live_billing"), operational, now)
    rows=metric_rows(metrics,clock)
    if rows:
        send_zabbix(rows)
    ecs_keys = {"nova.d29.fargate_vcpu_hours", "nova.d29.fargate_gib_hours"}
    ecs_samples_sent = ecs_keys.issubset({row["key"] for row in rows})
    print(json.dumps({"event":"nova_finops_cycle","status":"ok" if ecs_samples_sent else "partial" if rows else "no_supported_samples",
                      "ecs_samples_sent":ecs_samples_sent,
                      "metrics_sent":len(rows),"timestamp":clock}),flush=True)

def main():
    if not re.fullmatch(r"\d{12}",ACCOUNT):
        raise RuntimeError("FinOps AWS account scope is missing or invalid")
    api=clients()
    state={"billing_at":0,"pricing_at":0,"rates":{},"rds_records":{},"usage":{}}
    # Do not log runtime configuration, including values derived from identifiers.
    print(json.dumps({"event":"nova_finops_start"}),flush=True)
    while True:
        started=time.monotonic()
        try:
            cycle(api,state,dt.datetime.now(UTC))
        except Exception as exc:
            print("NOVA FinOps cycle failed: "+type(exc).__name__,flush=True)
        time.sleep(max(5,INTERVAL-(time.monotonic()-started)))

if __name__=="__main__":
    main()
