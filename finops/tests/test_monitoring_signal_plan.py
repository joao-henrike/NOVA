import copy
import importlib.util
import pathlib
import unittest

path = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "check-monitoring-signal-plan.py"
spec = importlib.util.spec_from_file_location("signal_guard", path)
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


def row(addr, after, before=None, actions=None):
    return {"address": addr, "mode": "managed", "change": {
        "before": before, "after": after, "after_unknown": {},
        "actions": actions or (["create"] if before is None else ["update"])}}


class MonitoringPlanTests(unittest.TestCase):
    def alarm(self, key):
        suffix, metric, period, evaluations, points, threshold, comparison, missing = g.ALARMS[key]
        return row("aws_cloudwatch_metric_alarm." + key, {
            "alarm_name": g.PREFIX + "-" + suffix, "namespace": g.NAMESPACE,
            "metric_name": metric, "statistic": "Sum", "period": period,
            "evaluation_periods": evaluations, "datapoints_to_alarm": points,
            "threshold": threshold, "comparison_operator": comparison,
            "treat_missing_data": missing, "alarm_actions": [], "ok_actions": [],
            "actions_enabled": True, "dimensions": {}})

    def filter(self, key):
        pattern, metric = g.FILTERS[key]
        return row('aws_cloudwatch_log_metric_filter.monitoring_signals["'+key+'"]', {
            "name": g.PREFIX + "-" + key, "log_group_name": "/ecs/"+g.PREFIX+"/monitoring",
            "pattern": pattern, "metric_transformation":[{"name":metric,"namespace":g.NAMESPACE,"value":"1"}]})

    def test_all_eight_signals(self):
        for key in g.ALARMS:
            self.assertTrue(g.validate_item(self.alarm(key)))
        for key in g.FILTERS:
            self.assertTrue(g.validate_item(self.filter(key)))

    def test_alarm_rejects_unreviewed_delivery_and_threshold(self):
        for field, value in (("alarm_actions", ["arn:aws:sns:us-east-1:123456789012:other"]),
                             ("threshold", 9), ("metric_query", [{"expression":"x"}]),
                             ("dimensions", {"Other":"resource"}), ("actions_enabled", False)):
            item = self.alarm("collector_heartbeat_missing")
            item["change"]["after"][field] = value
            self.assertFalse(g.validate_item(item), field)

    def test_filter_rejects_wrong_target_or_pattern(self):
        for field, value in (("log_group_name", "/other"), ("pattern", ""), ("name","wrong")):
            item = self.filter("cycle")
            item["change"]["after"][field] = value
            self.assertFalse(g.validate_item(item), field)

    def test_unknown_and_replacement_rejected(self):
        item = self.alarm("collector_cycle_failure")
        item["change"]["after_unknown"]["period"] = True
        self.assertFalse(g.validate_item(item))
        item["change"]["after_unknown"] = {}
        item["change"]["actions"] = ["delete","create"]
        self.assertFalse(g.validate_item(item))

    def test_cross_zone_only(self):
        before = {"name":g.PREFIX+"-grafana-tg","port":3000,"load_balancing_cross_zone_enabled":"use_load_balancer_configuration"}
        after = {**before,"load_balancing_cross_zone_enabled":"true"}
        item = row(g.TARGET,after,before)
        self.assertTrue(g.validate_item(item))
        item["change"]["after"]["port"] = 80
        self.assertFalse(g.validate_item(item))

    def test_duplicate_address_and_incomplete_plan(self):
        item = self.filter("cycle")
        self.assertFalse(g.validate({"resource_changes":[item,item]},item["address"]))
        self.assertFalse(g.validate({"complete":False,"resource_changes":[item]},item["address"]))
