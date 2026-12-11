import datetime as dt
import importlib.util
from pathlib import Path
import unittest

WORKER_PATH = Path(__file__).resolve().parents[1] / "cluster_worker.py"
WORKER_SPEC = importlib.util.spec_from_file_location("nova_finops_cluster_worker", WORKER_PATH)
if WORKER_SPEC is None or WORKER_SPEC.loader is None:
    raise RuntimeError("Unable to load the ECS FinOps worker module")
worker = importlib.util.module_from_spec(WORKER_SPEC)
WORKER_SPEC.loader.exec_module(worker)


class FinOpsClusterWorkerTests(unittest.TestCase):
    def test_project_cost_filter_is_bound_to_account_and_project_tags(self):
        value = worker.project_filter("123456789012")
        self.assertEqual(value["And"][0]["Dimensions"]["Key"], "LINKED_ACCOUNT")
        self.assertEqual(value["And"][0]["Dimensions"]["Values"], ["123456789012"])
        self.assertEqual(value["And"][1]["Tags"]["Key"], "Project")
        self.assertEqual(value["And"][1]["Tags"]["Values"], ["cloudstart"])
        self.assertEqual(value["And"][2]["Tags"]["Key"], "Environment")
        self.assertEqual(value["And"][2]["Tags"]["Values"], ["dev"])

    def test_cost_explorer_reader_uses_explicit_next_page_token(self):
        class FakeCostExplorer:
            def __init__(self):
                self.requests = []

            def get_cost_and_usage(self, **kwargs):
                self.requests.append(kwargs)
                if len(self.requests) == 1:
                    return {
                        "ResultsByTime": [{
                            "TimePeriod": {"Start": "2026-12-09", "End": "2026-12-10"},
                            "Estimated": False,
                            "Groups": [{
                                "Keys": ["Amazon Relational Database Service", "USE1-DB"],
                                "Metrics": {"UnblendedCost": {"Amount": "2.25"}},
                            }],
                        }],
                        "NextPageToken": "next-page",
                    }
                return {
                    "ResultsByTime": [{
                        "TimePeriod": {"Start": "2026-12-09", "End": "2026-12-10"},
                        "Estimated": False,
                        "Groups": [{
                            "Keys": ["Elastic Load Balancing", "USE1-ALB"],
                            "Metrics": {"UnblendedCost": {"Amount": "1.50"}},
                        }],
                    }]
                }

        client = FakeCostExplorer()
        rows, periods = worker.read_cost_rows(
            client, dt.date(2026, 12, 1), dt.date(2026, 12, 11),
            worker.account_filter("123456789012"),
            worker.primary_billing_view_arn("123456789012"),
        )
        self.assertEqual(len(client.requests), 2)
        self.assertEqual(client.requests[0]["BillingViewArn"],
                         "arn:aws:billing::123456789012:billingview/primary")
        self.assertNotIn("NextPageToken", client.requests[0])
        self.assertEqual(client.requests[1]["NextPageToken"], "next-page")
        self.assertEqual([row["amount"] for row in rows], [2.25, 1.5])
        self.assertFalse(periods[dt.date(2026, 12, 9)])

    def test_empty_tagged_scope_does_not_publish_zero_project_cost(self):
        today = dt.date(2026, 12, 10)
        result = worker.summarize_costs(
            [{"day": today, "service": "Amazon EC2", "usage": "USE1-NAT", "amount": 5.0}],
            {today: True}, [], {today: True}, today, 100.0)
        self.assertIn("nova.d28.account_cost_month_usd", result)
        self.assertNotIn("nova.d28.cost_month_usd", result)
        self.assertNotIn("nova.d28.forecast_month_usd", result)

    def test_month_forecast_uses_only_complete_days(self):
        today = dt.date(2026, 12, 10)
        periods = {dt.date(2026, 12, day): day == 10 for day in range(1, 11)}
        daily = {day: 10.0 for day in periods}
        self.assertEqual(worker.forecast_month(90.0, daily, periods, today), 300.0)

    def test_native_cost_explorer_forecast_adds_future_days_to_actual_mtd(self):
        class FakeCostExplorer:
            def get_cost_forecast(self, **kwargs):
                self.request = kwargs
                return {"ForecastResultsByTime": [
                    {"TimePeriod":{"Start":"2026-12-10","End":"2026-12-11"},
                     "MeanValue":"999","PredictionIntervalLowerBound":"800",
                     "PredictionIntervalUpperBound":"1200"},
                    {"TimePeriod":{"Start":"2026-12-11","End":"2026-12-12"},
                     "MeanValue":"20","PredictionIntervalLowerBound":"15",
                     "PredictionIntervalUpperBound":"25"},
                    {"TimePeriod":{"Start":"2026-12-12","End":"2026-12-13"},
                     "MeanValue":"21","PredictionIntervalLowerBound":"16",
                     "PredictionIntervalUpperBound":"26"},
                    {"TimePeriod":{"Start":"2026-12-13","End":"2026-12-14"},
                     "MeanValue":"22","PredictionIntervalLowerBound":"17",
                     "PredictionIntervalUpperBound":"27"},
                ]}
        client = FakeCostExplorer()
        result = worker.native_cost_forecast(
            client,"123456789012",90.0,dt.date(2026,12,10))
        self.assertEqual(result["nova.d28.account_forecast_month_usd"],153.0)
        self.assertEqual(result["nova.d28.account_forecast_month_p85_lower_usd"],138.0)
        self.assertEqual(result["nova.d28.account_forecast_month_p85_upper_usd"],168.0)
        self.assertEqual(client.request["Filter"]["Dimensions"]["Key"],"LINKED_ACCOUNT")
        self.assertNotIn("Tags",client.request["Filter"])
        self.assertEqual(client.request["Granularity"],"DAILY")
        self.assertEqual(client.request["PredictionIntervalLevel"],85)
        self.assertEqual(client.request["BillingViewArn"],
                         "arn:aws:billing::123456789012:billingview/primary")
        self.assertEqual(client.request["TimePeriod"]["Start"],"2026-12-10")
        self.assertEqual(client.request["TimePeriod"]["End"],"2027-01-01")

    def test_cost_anomaly_count_uses_existing_monitor_only(self):
        class FakePaginator:
            def paginate(self, **kwargs):
                self.request = kwargs
                yield {"Anomalies":[{"AnomalyId":"a"},{"AnomalyId":"b"}]}
        class FakeCostExplorer:
            def get_paginator(self, name):
                self.name = name
                self.paginator = FakePaginator()
                return self.paginator
        client = FakeCostExplorer()
        self.assertEqual(
            worker.cost_anomaly_count(client,"arn:aws:ce::123456789012:anomalymonitor/test",
                                      dt.date(2026,12,10)),2)
        self.assertEqual(client.name,"get_anomalies")
        self.assertEqual(client.paginator.request["MonitorArn"],
                         "arn:aws:ce::123456789012:anomalymonitor/test")
        self.assertEqual(client.paginator.request["DateInterval"]["EndDate"], "2026-12-10")

    def test_cost_summary_separates_billing_and_resource_services(self):
        today = dt.date(2026, 12, 10)
        rows = [
            {"day": dt.date(2026,12,9), "service": "Amazon Relational Database Service", "usage": "DB", "amount": 2.0},
            {"day": dt.date(2026,12,9), "service": "Elastic Load Balancing", "usage": "ALB", "amount": 1.0},
            {"day": dt.date(2026,12,9), "service": "Amazon Elastic Compute Cloud", "usage": "USE1-NatGateway-Hours", "amount": 0.5},
            {"day": dt.date(2026,12,9), "service": "Amazon CloudWatch", "usage": "Logs", "amount": 0.25},
            {"day": dt.date(2026,12,9), "service": "Amazon Elastic Container Registry", "usage": "Storage", "amount": 0.1},
        ]
        days = {dt.date(2026,12,8): False, dt.date(2026,12,9): False, today: True}
        result = worker.summarize_costs(rows, days, rows, days, today, 10.0)
        self.assertEqual(result["nova.d28.cost_daily_usd"], 3.85)
        self.assertEqual(result["nova.d28.cost_month_usd"], 3.85)
        self.assertEqual(result["nova.d28.budget_used_pct"], 38.5)
        self.assertEqual(result["nova.d29.rds_cost_usd"], 2.0)
        self.assertEqual(result["nova.d29.alb_cost_usd"], 1.0)
        self.assertEqual(result["nova.d29.nat_cost_usd"], 0.5)
        self.assertEqual(result["nova.d29.cloudwatch_cost_usd"], 0.25)
        self.assertEqual(result["nova.d29.ecr_cost_usd"], 0.1)
        self.assertIn("nova.d28.tag_coverage_pct", result)

    def test_price_requires_one_exact_sku(self):
        product = {
            "product": {"sku": "one"},
            "terms": {
                "OnDemand": {
                    "offer": {
                        "priceDimensions": {
                            "rate": {
                                "beginRange": "0",
                                "endRange": "Inf",
                                "unit": "Hrs",
                                "pricePerUnit": {"USD": "0.04"},
                            }
                        }
                    }
                }
            },
        }
        # Test the pure pricing-dimension reducer without AWS calls by constructing
        # a tiny fake client and patching the product query function.
        class Fake:
            def get_products(self, **kwargs):
                import json
                return {"PriceList":[json.dumps(product)]}
        self.assertEqual(worker.unique_rate(Fake(), "AmazonEC2", {}, {"Hrs"}), 0.04)

    def test_lowercase_aws_price_units(self):
        import json
        class Fake:
            def get_products(self, **kwargs):
                return {"PriceList": [json.dumps({
                    "product": {"sku": "fixture"},
                    "terms": {"OnDemand": {"term": {"priceDimensions": {
                        "rate": {"unit": "hours", "beginRange": "0", "endRange": "Inf",
                                 "pricePerUnit": {"USD": "0.0404800000"}}
                    }}}}
                })]}
        self.assertEqual(worker.unique_rate(Fake(), "AmazonECS", {}, {"Hours"}), 0.04048)
        self.assertEqual(worker.first_tier_rate(Fake(), "AmazonECS", {}, {"Hours"}), 0.04048)
        self.assertIsNone(worker.unique_rate(Fake(), "AmazonECS", {}, {"GB"}))

    def test_billing_errors_are_safe_identifiers(self):
        class FakeError(Exception):
            response = {"Error": {"Code": "AccessDeniedException", "Message": "private"}}
        self.assertEqual(worker.safe_error_code(FakeError()), "AccessDeniedException")
        FakeError.response["Error"]["Code"] = "private"
        self.assertEqual(worker.safe_error_code(FakeError()), "FakeError")

    def test_zabbix_metric_allowlist_only_accepts_finops_hosts(self):
        rows = worker.metric_rows({
            "nova.d28.cost_month_usd": 9.75,
            "nova.d29.fargate_vcpu_hours": 1.5,
            "nova.d99.untrusted": 500,
            "nova.d30.estimated_savings_usd": float("nan"),
        }, 1234567890)
        self.assertEqual([(x["host"], x["key"], x["value"]) for x in rows], [
            ("NOVA-D28","nova.d28.cost_month_usd","9.75"),
            ("NOVA-D29","nova.d29.fargate_vcpu_hours","1.5"),
        ])

    def test_fargate_sample_cost_uses_exact_public_rates_for_one_architecture(self):
        estimate = worker.fargate_cycle_cost(
            {"X86_64": {"vcpu_hours": 0.5, "gib_hours": 1.0}},
            {"fargate_x86_64_vcpu": 0.04, "fargate_x86_64_gib": 0.004},
        )
        self.assertAlmostEqual(estimate, 0.024)

    def test_fargate_sample_cost_stays_missing_for_mixed_or_unpriced_architectures(self):
        rates = {"fargate_x86_64_vcpu": 0.04, "fargate_x86_64_gib": 0.004}
        mixed = {
            "X86_64": {"vcpu_hours": 0.5, "gib_hours": 1.0},
            "ARM64": {"vcpu_hours": 0.25, "gib_hours": 0.5},
        }
        self.assertIsNone(worker.fargate_cycle_cost(mixed, rates))
        missing = {"X86_64": {"vcpu_hours": 0.5, "gib_hours": 1.0}}
        self.assertIsNone(worker.fargate_cycle_cost(missing, {}))

    def test_capacity_estimate_is_missing_when_public_rates_are_unavailable(self):
        now = dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc)
        cluster = "cloudstart-dev-cluster"
        services = {}
        definitions = {}
        for name in ("frontend", "backend"):
            service_name = "cloudstart-dev-" + name
            definition_arn = "task-definition/" + name
            services[service_name] = {
                "runningCount": 2,
                "taskDefinition": definition_arn,
            }
            definitions[definition_arn] = {"cpu": "256", "memory": "512"}
        class FakeAutoscaling:
            def describe_scalable_targets(self, **kwargs):
                return {"ScalableTargets": [{"MinCapacity": 1}]}
        class FakeCloudWatch:
            def get_metric_statistics(self, **kwargs):
                return {"Datapoints": [{"Average": 1.0}]}
        clients = {"autoscaling": FakeAutoscaling(), "cloudwatch": FakeCloudWatch()}
        usage = {"services": services, "definitions": definitions}
        idle, savings = worker.capacity_recommendations(
            clients, usage, {}, cluster, now
        )
        self.assertEqual(idle, 2)
        self.assertIsNone(savings)

    def test_capacity_savings_only_use_price_complete_for_both_services(self):
        now = dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc)
        cluster = "cloudstart-dev-cluster"
        services = {}
        definitions = {}
        rates = {}
        for name in ("frontend", "backend"):
            service_name = "cloudstart-dev-" + name
            definition_arn = "task-definition/" + name
            services[service_name] = {
                "runningCount": 2,
                "taskDefinition": definition_arn,
            }
            definitions[definition_arn] = {"cpu": "256", "memory": "512"}
            rates["fargate_x86_64_vcpu"] = 0.04
            rates["fargate_x86_64_gib"] = 0.004
        class FakeAutoscaling:
            def describe_scalable_targets(self, **kwargs):
                return {"ScalableTargets": [{"MinCapacity": 1}]}
        class FakeCloudWatch:
            def get_metric_statistics(self, **kwargs):
                return {"Datapoints": [{"Average": 1.0}]}
        clients = {"autoscaling": FakeAutoscaling(), "cloudwatch": FakeCloudWatch()}
        usage = {"services": services, "definitions": definitions}
        idle, savings = worker.capacity_recommendations(
            clients, usage, rates, cluster, now
        )
        self.assertEqual(idle, 2)
        self.assertAlmostEqual(savings, 730.0 * (0.25 * 0.04 + 0.5 * 0.004) * 2)

    def test_ecs_inventory_paginates_and_ignores_pending_tasks(self):
        now = dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc)
        class FakeECS:
            def __init__(self):
                self.requests = []
            def describe_services(self, **kwargs):
                return {"services": [{"runningCount": 2, "deployments": [{"rolloutState": "COMPLETED"}]}]}
            def list_tasks(self, **kwargs):
                self.requests.append(kwargs)
                if "nextToken" not in kwargs:
                    return {"taskArns": ["first"], "nextToken": "next"}
                return {"taskArns": ["second", "pending"]}
            def describe_tasks(self, **kwargs):
                return {"tasks": [dict(taskDefinitionArn="definition",
                    lastStatus="PENDING" if arn == "pending" else "RUNNING",
                    healthStatus="HEALTHY",
                    createdAt=now-dt.timedelta(seconds=worker.INTERVAL+10),
                    startedAt=now-dt.timedelta(seconds=worker.INTERVAL))
                    for arn in kwargs["tasks"]]}
            def describe_task_definition(self, **kwargs):
                return {"taskDefinition": {"cpu": "1024", "memory": "2048"}}
        ecs = FakeECS()
        usage = worker.collect_ecs_usage(ecs, "cluster", ["service"], now)
        self.assertEqual(ecs.requests[1]["nextToken"], "next")
        self.assertAlmostEqual(usage["vcpu_hours"], 2 * worker.INTERVAL / 3600)
        self.assertAlmostEqual(usage["gib_hours"], 4 * worker.INTERVAL / 3600)
        self.assertEqual(usage["operational"]["nova.d03.healthy_tasks"], 2)
        self.assertEqual(usage["operational"]["nova.d03.task_start_seconds"], 10)
        self.assertEqual(usage["operational"]["nova.d03.deployment_failures"], 0)

    def test_ecs_inventory_mismatch_does_not_return_partial_totals(self):
        class FakeECS:
            def describe_services(self, **kwargs):
                return {"services": [{"runningCount": 1}]}
            def list_tasks(self, **kwargs):
                return {"taskArns": []}
        with self.assertRaisesRegex(RuntimeError, "running task count changed"):
            worker.collect_ecs_usage(FakeECS(), "cluster", ["service"],
                                     dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc))

    def test_failed_ecs_refresh_does_not_republish_stale_usage(self):
        from unittest.mock import patch
        now = dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc)
        clock = int(now.timestamp())
        state = {"billing_at": clock, "pricing_at": clock,
                 "rates": {"fargate_x86_64_vcpu": 0.04}, "usage": {
                     "usage_by_architecture": {"X86_64": {"vcpu_hours": 1, "gib_hours": 2}}}}
        with patch("builtins.open"), patch.object(worker.os, "replace"), \
                patch.object(worker, "collect_ecs_usage", side_effect=RuntimeError), \
                patch.object(worker, "send_zabbix") as sender, \
                patch("builtins.print") as log:
            worker.cycle({"ecs": object()}, state, now)
        self.assertEqual(state["usage"], {})
        rows = sender.call_args.args[0]
        self.assertNotIn("nova.d29.fargate_cost_estimated_usd", [row["key"] for row in rows])
        import json
        event = json.loads(log.call_args.args[0])
        self.assertFalse(event["ecs_samples_sent"])
        self.assertEqual(event["status"], "partial")

    def test_cross_dashboard_and_control_metrics_are_explicitly_allowed(self):
        rows = worker.metric_rows({"nova.d01.cost_month_usd": 12,
                                   "nova.d03.healthy_tasks": 2,
                                   "nova.d03.unapproved": 1,
                                   "nova.finops.ecs_ok": 1,
                                   "nova.finops.unapproved": 1}, 100)
        self.assertEqual([(r["host"], r["key"]) for r in rows], [
            ("NOVA-D01", "nova.d01.cost_month_usd"),
            ("NOVA-D03", "nova.d03.healthy_tasks"),
            ("NOVA-Collector", "nova.finops.ecs_ok")])

    def test_calculator_is_read_only_and_capacity_changes_are_not_called(self):
        from pathlib import Path
        source = Path("finops/cluster_worker.py").read_text()
        self.assertIn("get_workload_estimate", source)
        self.assertNotIn("create_workload_estimate", source)
        self.assertNotIn("put_budget", source)
        self.assertNotIn("register_scalable_target", source)
        self.assertNotIn("update_service", source)


if __name__ == "__main__":
    unittest.main()
