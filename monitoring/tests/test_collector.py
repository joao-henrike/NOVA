"""Offline collector contract tests. No real AWS or Zabbix calls."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from monitoring import collector

ROOT = Path(__file__).resolve().parents[1]
FINOPS_DASHBOARDS = {
    "nova-28-finops-global",
    "nova-29-finops-resources",
    "nova-30-finops-optimization",
}


def catalog():
    docs = []
    for f in sorted((ROOT/"grafana"/"dashboards").rglob("*.json")):
        d = json.loads(f.read_text())
        panels = []
        for panel in d["panels"]:
            source = panel.get("datasource", {}).get("uid", "")
            include_text = panel.get("type") == "text" and (
                d["uid"] in FINOPS_DASHBOARDS or panel["title"].startswith("Seção | ")
                or panel["title"] == "NOVA | Contexto e leitura")
            if source not in ("nova-cloudwatch", "nova-zabbix") and not include_text:
                continue
            panels.append({
                "title": panel["title"],
                "unit": panel.get("fieldConfig", {}).get("defaults", {}).get("unit", "short"),
                "source": source,
                "type": panel["type"],
                "gridPos": panel["gridPos"],
                "fieldConfig": panel.get("fieldConfig", {}),
                "options": panel.get("options", {}),
                "target": panel.get("targets", [None])[0],
            })
        docs.append({"uid": d["uid"], "title": d["title"], "panels": panels})
    return docs


class CollectorTests(unittest.TestCase):
    def test_catalog(self):
        docs = catalog()
        self.assertEqual(len(docs), 30)
        metric_count = sum(p["type"] != "text" for d in docs for p in d["panels"])
        self.assertEqual(metric_count, 625)
        self.assertGreater(sum(len(d["panels"]) for d in docs), 641)
        specs, items, live = collector.inventory(docs, {
            "project": "demo", "cluster": "demo-cluster",
        })
        self.assertLess(len(specs), 458)
        self.assertGreater(len(specs), 0)
        self.assertTrue(all(len("zbx-"+d[0]) <= 40 for d in live))
        self.assertTrue(collector.IMPLEMENTED <= {key for _, key in items})
        for doc in live:
            dashboard = collector.live_dashboard(doc, collector.IMPLEMENTED)
            metric_panels = [p for p in dashboard["panels"] if p["type"] != "text"]
            self.assertTrue(all(
                p.get("datasource", {}).get("uid") == "nova-zabbix"
                for p in metric_panels
            ))
            self.assertTrue(metric_panels)
            if doc[0] in FINOPS_DASHBOARDS:
                self.assertTrue(any(p["type"] in {"stat", "gauge", "timeseries"} for p in metric_panels))
            else:
                self.assertTrue(any(p.get("type") == "timeseries" for p in metric_panels))
            if doc[0] not in FINOPS_DASHBOARDS:
                # Preserve the executive KPI layout and operational section hierarchy.
                self.assertEqual(dashboard["panels"][0]["type"], "text")
                self.assertTrue(any(p["type"] == "stat" for p in metric_panels))
                self.assertTrue(all(p["gridPos"]["y"] >= 4 for p in metric_panels))
            panels = dashboard["panels"]
            self.assertEqual(len({p["id"] for p in panels}), len(panels))
            for i, p in enumerate(panels):
                a = p["gridPos"]
                for q in panels[i+1:]:
                    b = q["gridPos"]
                    self.assertFalse(a["x"] < b["x"]+b["w"] and b["x"] < a["x"]+a["w"]
                                     and a["y"] < b["y"]+b["h"] and b["y"] < a["y"]+a["h"])

    def test_finops_dashboards_keep_professional_layout_and_requirement_sections(self):
        docs = {doc[0]: doc for doc in collector.inventory(
            catalog(), {"project": "cloudstart", "cluster": "cloudstart-dev-cluster"}
        )[2]}
        global_dashboard = collector.live_dashboard(
            docs["nova-28-finops-global"], collector.IMPLEMENTED
        )
        self.assertTrue(any(p["type"] == "stat" for p in global_dashboard["panels"]))
        self.assertTrue(any(p["type"] == "gauge" for p in global_dashboard["panels"]))
        self.assertTrue(any(
            p["type"] == "text" and "Confiabilidade" in p.get("options", {}).get("content", "")
            for p in global_dashboard["panels"]
        ))
        resources = collector.live_dashboard(
            docs["nova-29-finops-resources"], collector.IMPLEMENTED
        )
        self.assertTrue(any(
            p["type"] == "text" and p["title"].startswith("Requisitos")
            for p in resources["panels"]
        ))
        optimization = collector.live_dashboard(
            docs["nova-30-finops-optimization"], collector.IMPLEMENTED
        )
        self.assertTrue(any(
            p["type"] == "timeseries" and "PENDENTE | Economia realizada" in p["title"]
            for p in optimization["panels"]
        ))

    def test_finops_alerts_are_idempotent_and_require_multiple_observations(self):
        class FakeZabbix:
            def __init__(self):
                self.triggers = {}
            def call(self, method, params):
                if method == "trigger.get":
                    self.assert_host = params["host"]
                    found = self.triggers.get(params["filter"]["description"][0])
                    return [found] if found else []
                if method == "trigger.create":
                    self.triggers[params["description"]] = {
                        "triggerid": str(len(self.triggers)+1),
                        "expression": params["expression"]}
                else:
                    raise AssertionError(method)
        z = FakeZabbix()
        collector.ensure_triggers(z, 900)
        collector.ensure_triggers(z, 900)
        self.assertEqual(z.assert_host, collector.CONTROL)
        self.assertEqual(len(z.triggers), 6)
        self.assertIn("count(/NOVA-Collector/nova.finops.ecs_ok,#3)=3",
                      z.triggers["NOVA FinOps ECS inventory repeatedly unavailable"]["expression"])
        self.assertIn("count(/NOVA-Collector/nova.finops.billing_account_ok,#2)=2",
                      z.triggers["NOVA FinOps account billing repeatedly unavailable"]["expression"])

    def test_restore_cursors_preserves_newer_acknowledged_values(self):
        class FakeZabbix:
            def call(self, method, params):
                if method == "host.get":
                    return [{"hostid": "1"}]
                if method == "item.get":
                    return [
                        {"itemid": "11", "key_": "old", "lastclock": "100"},
                        {"itemid": "12", "key_": "new", "lastclock": "150"},
                        {"itemid": "13", "key_": "unmanaged", "lastclock": "999"},
                    ]
                raise AssertionError(method)

        items = {("host", "old"): ("Old", ""), ("host", "new"): ("New", "")}
        last = {("host", "new"): 200}
        collector.restore_cursors(FakeZabbix(), items, last)
        self.assertEqual(last, {("host", "old"): 100, ("host", "new"): 200})

    def test_sender_default_and_invalid_remote_config(self):
        self.assertEqual(collector.sender_config({}), ("127.0.0.1", "127.0.0.1", None))
        remote = {
            "NOVA_ZABBIX_SENDER_HOST": "zabbix.monitoring.internal",
            "NOVA_ZABBIX_TRAPPER_HOST": "collector.monitoring.internal",
            "NOVA_ZABBIX_SENDER_CA": "/ca.pem",
            "NOVA_ZABBIX_SENDER_CERT": "/cert.pem",
            "NOVA_ZABBIX_SENDER_KEY": "/key.pem",
            "NOVA_ZABBIX_SENDER_ISSUER": "CN=NOVA Monitoring Client CA,O=NOVA",
            "NOVA_ZABBIX_SENDER_SUBJECT": "CN=collector.monitoring.internal,O=NOVA",
        }
        for key, value in (
            ("NOVA_ZABBIX_SENDER_HOST", "example.com"),
            ("NOVA_ZABBIX_SENDER_HOST", "10.20.1.2"),
            ("NOVA_ZABBIX_TRAPPER_HOST", "0.0.0.0/0"),
            ("NOVA_ZABBIX_TRAPPER_HOST", "zabbix.monitoring.internal"),
            ("NOVA_ZABBIX_SENDER_KEY", ""),
            ("NOVA_ZABBIX_SENDER_ISSUER", ""),
            ("NOVA_ZABBIX_SENDER_SUBJECT", ""),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                collector.sender_config({**remote, key: value})
        with patch.object(collector.ssl, "create_default_context") as factory:
            self.assertEqual(collector.sender_config(remote), (
                remote["NOVA_ZABBIX_SENDER_HOST"],
                remote["NOVA_ZABBIX_TRAPPER_HOST"],
                factory.return_value,
            ))
            factory.assert_called_once_with(collector.ssl.Purpose.SERVER_AUTH, cafile="/ca.pem")
            factory.return_value.load_cert_chain.assert_called_once_with(
                certfile="/cert.pem", keyfile="/key.pem"
            )

    def test_sender_identity_is_explicit_and_certificate_only(self):
        self.assertIsNone(collector.sender_identity({}))
        remote = {
            "NOVA_ZABBIX_SENDER_HOST": "zabbix.monitoring.internal",
            "NOVA_ZABBIX_SENDER_ISSUER": "CN=NOVA Monitoring Client CA,O=NOVA",
            "NOVA_ZABBIX_SENDER_SUBJECT": "CN=collector.monitoring.internal,O=NOVA",
        }
        self.assertEqual(collector.sender_identity(remote), {
            "tls_accept": "4",
            "tls_issuer": remote["NOVA_ZABBIX_SENDER_ISSUER"],
            "tls_subject": remote["NOVA_ZABBIX_SENDER_SUBJECT"],
        })
        for key, value in (
            ("NOVA_ZABBIX_SENDER_ISSUER", ""),
            ("NOVA_ZABBIX_SENDER_SUBJECT", ""),
            ("NOVA_ZABBIX_SENDER_SUBJECT", "bad\nsubject"),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                collector.sender_identity({**remote, key: value})

    def test_new_remote_zabbix_hosts_are_created_certificate_only(self):
        class FakeZabbix:
            def __init__(self):
                self.created = None

            def call(self, method, params):
                if method == "host.get":
                    return []
                if method == "host.create":
                    self.created = params
                    return {"hostids": ["new-host"]}
                raise AssertionError(method)

        z = FakeZabbix()
        identity = {
            "tls_accept": "4",
            "tls_issuer": "CN=CA",
            "tls_subject": "CN=collector.internal",
        }
        result = collector.ensure_host(z, "group-1", "NOVA-D01", identity)
        self.assertEqual(result, "new-host")
        self.assertEqual(z.created["tls_accept"], "4")
        self.assertEqual(z.created["tls_issuer"], "CN=CA")
        self.assertEqual(z.created["tls_subject"], "CN=collector.internal")

    def test_existing_remote_zabbix_hosts_require_exact_tls_policy_without_mutation(self):
        class FakeZabbix:
            def __init__(self, tls):
                self.tls = tls
                self.mutations = []

            def call(self, method, params):
                if method == "host.get":
                    return [{"hostid": "existing-host", **self.tls}]
                self.mutations.append((method, params))
                raise AssertionError("Existing host TLS policy must not be mutated")

        identity = {
            "tls_accept": "4",
            "tls_issuer": "CN=CA",
            "tls_subject": "CN=collector.internal",
        }
        accepted = FakeZabbix(identity)
        self.assertEqual(
            collector.ensure_host(accepted, "group-1", "NOVA-D01", identity),
            "existing-host",
        )
        rejected = FakeZabbix({"tls_accept": "1", "tls_issuer": "", "tls_subject": ""})
        with self.assertRaisesRegex(ValueError, "reviewed migration"):
            collector.ensure_host(rejected, "group-1", "NOVA-D01", identity)
        self.assertEqual(rejected.mutations, [])

    def test_remote_sender_no_plaintext_fallback(self):
        with patch.object(collector.socket, "create_connection") as connect:
            with self.assertRaises(ValueError):
                collector.sender([], "zabbix.monitoring.internal")
            connect.assert_not_called()

    def test_remote_sender_authenticated_socket(self):
        import struct

        context = collector.ssl.SSLContext(collector.ssl.PROTOCOL_TLS_CLIENT)
        payload = json.dumps({
            "response": "success", "info": "processed: 1; failed: 0; total: 1"
        }).encode()
        with patch.object(collector.socket, "create_connection") as connect, patch.object(
            context, "wrap_socket"
        ) as wrap:
            conn = wrap.return_value.__enter__.return_value
            conn.recv.side_effect = [
                b"ZBXD\x01" + struct.pack("<Q", len(payload)),
                payload,
            ]
            collector.sender(
                [{"host": "NOVA", "key": "x"}],
                "zabbix.monitoring.internal",
                context,
            )
            connect.assert_called_once_with(("zabbix.monitoring.internal", 10051), timeout=12)
            wrap.assert_called_once_with(
                connect.return_value.__enter__.return_value,
                server_hostname="zabbix.monitoring.internal",
            )
            conn.sendall.assert_called_once()

    def test_existing_trapper_source_is_not_implicitly_rewritten(self):
        class FakeZabbix:
            def call(self, method, params):
                if method == "hostgroup.get":
                    return [{"groupid": "1"}]
                if method == "host.get":
                    return [{"hostid": "2"}]
                if method == "item.get":
                    return [{
                        "itemid": "3", "key_": "metric", "name": "Metric",
                        "type": "2", "value_type": "0", "trapper_hosts": "127.0.0.1",
                    }]
                raise AssertionError(method)

        items = {("host", "metric"): ("Metric", "")}
        self.assertEqual(collector.ensure_items(FakeZabbix(), items), "1")
        with self.assertRaisesRegex(ValueError, "reviewed migration"):
            collector.ensure_items(FakeZabbix(), items, "collector.monitoring.internal")

    def test_metric_identity_stable(self):
        a = {
            "namespace": "AWS/ECS", "metricName": "CPUUtilization",
            "dimensions": {"a": "b", "c": "d"},
            "statistic": "Average", "period": "300",
        }
        b = {**a, "dimensions": {"c": "d", "a": "b"}}
        self.assertEqual(collector.metric_identity(a), collector.metric_identity(b))

    def test_missing_data_is_not_zero(self):
        self.assertIsNone(collector.row("host", "item", None, 1))
        self.assertIsNone(collector.row("host", "item", float("nan"), 1))
        self.assertEqual(collector.row("host", "item", 0, 1)["value"], "0.0")

    def test_coverage_distinguishes_missing_stale_and_ineligible(self):
        spec = {"dimensions": {"ServiceName": "nova"}, "period": 300}
        specs = {
            "fresh": spec, "stale": spec, "missing": spec,
            "ineligible": {**spec, "dimensions": {"ServiceName": None}},
        }
        values = {
            "fresh": {9990: 0}, "stale": {8000: 12},
            "unknown": {9990: 5}, "ineligible": {9990: 5},
        }
        self.assertEqual(
            collector.coverage(specs, values, 10000),
            {"expected": 3, "available": 2, "not_applicable": 1,
             "missing": 1, "stale": 1, "fresh": 1},
        )

    def test_no_data_does_not_become_success(self):
        spec = {"dimensions": {}, "period": 300}
        result = collector.coverage({"a": spec}, {"a": {}}, 10000)
        self.assertEqual(result["missing"], 1)
        self.assertEqual(result["fresh"], 0)
        self.assertEqual(
            collector.coverage({"a": spec}, {"a": {10001: 2}}, 10000)["fresh"],
            0,
        )

    def test_metric_data_parsing(self):
        import datetime as dt
        import xml.etree.ElementTree as ET

        aws = collector.AWS("us-east-1")
        spec = {
            "namespace": "AWS/ECS", "metricName": "CPUUtilization",
            "dimensions": {"ServiceName": "a"},
            "statistic": "Average", "period": "300",
        }
        xml = ET.fromstring("""<GetMetricDataResponse><GetMetricDataResult><MetricDataResults>
          <member><Id>m1</Id><StatusCode>Complete</StatusCode><Timestamps><member>2026-01-01T00:00:00Z</member></Timestamps><Values><member>13.5</member></Values></member>
          <member><Id>m2</Id><StatusCode>PartialData</StatusCode><Timestamps><member>2026-01-01T00:00:00Z</member></Timestamps><Values><member>0</member></Values></member>
        </MetricDataResults></GetMetricDataResult></GetMetricDataResponse>""")
        with patch.object(aws, "query", return_value=xml) as query:
            result = aws.metric_data(
                {"a": spec, "b": spec, "c": {**spec, "dimensions": {"ServiceName": None}}},
                dt.datetime(2026,1,1,0,15,tzinfo=dt.timezone.utc),
            )
        self.assertEqual(list(result), ["a"])
        self.assertEqual(list(result["a"].values()), [13.5])
        self.assertEqual(query.call_args.args[1], "GetMetricData")
        self.assertNotIn("MetricDataQueries.member.3.Id", query.call_args.args[3])


if __name__ == "__main__":
    unittest.main()
