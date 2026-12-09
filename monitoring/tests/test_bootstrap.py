"""Contract tests for the monitoring-only bootstrap; no live API or AWS calls."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from monitoring import bootstrap


class MonitoringTests(unittest.TestCase):
    def test_independent_zabbix_credential_is_independent_of_grafana(self):
        independent = "synthetic-zabbix-password-32-characters-minimum"
        self.assertEqual(bootstrap.resolve_zabbix_password({
            "GRAFANA_PASSWORD": "before", "ZABBIX_PASSWORD": independent}), independent)
        self.assertEqual(bootstrap.resolve_zabbix_password({
            "GRAFANA_PASSWORD": "after", "ZABBIX_PASSWORD": independent}), independent)

    def test_zabbix_password_is_required_and_never_derived(self):
        for env in ({}, {"GRAFANA_PASSWORD": "legacy"},
                    {"ZABBIX_PASSWORD": ""}, {"ZABBIX_PASSWORD": "too-short"}):
            with self.subTest(env=env), self.assertRaises(bootstrap.MonitoringError):
                bootstrap.resolve_zabbix_password(env)


    def test_dashboard_uses_live_zabbix_and_cloudwatch_data_sources(self):
        result = bootstrap.dashboards(
            "cloudstart-dev-cluster", "cloudstart-dev-db",
            "cloudstart-dev-monitoring-db", "us-east-1", True,
        )
        self.assertEqual(len(result), 2)
        dashboard = result[0]
        self.assertEqual(dashboard["uid"], "nova-monitoring")
        self.assertEqual(len(dashboard["panels"]), 8)
        availability = result[1]
        self.assertEqual(availability["uid"], "nova-frontend-availability")
        self.assertEqual(len(availability["panels"]), 4)
        self.assertEqual(
            availability["panels"][0]["targets"][0]["item"]["filter"],
            "Failed step of scenario NOVA frontend availability",
        )
        self.assertEqual(
            availability["panels"][1]["targets"][0]["item"]["filter"],
            "Response time for step Nginx health of scenario NOVA frontend availability",
        )
        sources = [p["datasource"]["uid"] for p in dashboard["panels"]]
        self.assertEqual(sources[:2], ["nova-zabbix", "nova-zabbix"])
        self.assertEqual(sources[2:], ["nova-cloudwatch"] * 6)
        for panel in result[0]["panels"][2:]:
            target = panel["targets"][0]
            self.assertEqual(target["metricQueryType"], 0)
            self.assertEqual(target["metricEditorMode"], 0)
            self.assertRegex(target["id"], r"^m[3-8]$")
            self.assertEqual(target["queryMode"], "Metrics")
        first, second = result[0]["panels"][:2]
        self.assertEqual(
            first["targets"][0]["item"]["filter"],
            "Failed step of scenario NOVA internal health",
        )
        self.assertEqual(
            second["targets"][0]["item"]["filter"],
            "Response time for step Grafana API of scenario NOVA internal health",
        )
        # Regex item filters have regressed in recent Grafana Zabbix plugin
        # versions. These names are created automatically by the web scenario.
        self.assertFalse(first["targets"][0]["item"]["filter"].startswith("/"))
        self.assertFalse(second["targets"][0]["item"]["filter"].startswith("/"))
        self.assertNotIn("application", first["targets"][0])
        self.assertNotIn("application", second["targets"][0])
        rds = dashboard["panels"][-1]["targets"][0]
        self.assertEqual(rds["dimensions"]["DBInstanceIdentifier"], "cloudstart-dev-monitoring-db")
        self.assertEqual(rds["namespace"], "AWS/RDS")
        self.assertEqual(result, bootstrap.dashboards(
            "cloudstart-dev-cluster", "cloudstart-dev-db",
            "cloudstart-dev-monitoring-db", "us-east-1", True,
        ))

    def test_local_dashboard_does_not_require_cloudwatch_credentials(self):
        dash = bootstrap.dashboards("c", "a", "b", "us-east-1", False)[0]
        self.assertEqual(len(dash["panels"]), 2)
        self.assertEqual({p["datasource"]["uid"] for p in dash["panels"]}, {"nova-zabbix"})

    def test_zabbix_provision_is_idempotent(self):
        z = bootstrap.Zabbix("http://example.invalid/api")
        calls = []
        state = {"group": False, "host": False, "test": False, "trigger": False}

        def fake_call(method, params=None):
            calls.append((method, params))
            if method == "hostgroup.get":
                return [{"groupid": "5"}] if state["group"] else []
            if method == "hostgroup.create":
                state["group"] = True
                return {"groupids": ["5"]}
            if method == "host.get":
                return [{"hostid": "9"}] if state["host"] else []
            if method == "host.create":
                state["host"] = True
                return {"hostids": ["9"]}
            if method == "httptest.get":
                return ([{"httptestid": "2", "delay": "1m", "retries": "2",
                          "steps": [
                              {"httpstepid": "11", "name": "Zabbix Web", "no": "1",
                               "url": "http://internal-web/", "status_codes": "200-399"},
                              {"httpstepid": "12", "name": "Grafana API", "no": "2",
                               "url": "http://grafana/api/health", "status_codes": "200"},
                          ]}] if state["test"] else [])
            if method == "httptest.create":
                state["test"] = True
                return {"httptestids": ["2"]}
            if method == "httptest.update":
                return {"httptestids": ["2"]}
            if method == "trigger.get":
                return [{"triggerid": "3"}] if state["trigger"] else []
            if method == "trigger.create":
                state["trigger"] = True
                return {"triggerids": ["3"]}
            raise AssertionError(method)

        z.call = fake_call
        for _ in range(2):
            z.ensure_health_checks("http://internal-web/", "http://grafana/api/health")
        methods = [call[0] for call in calls]
        for action in ("hostgroup.create", "host.create", "httptest.create", "trigger.create"):
            self.assertEqual(methods.count(action), 1, action)
        self.assertEqual(methods.count("httptest.update"), 0)
        self.assertEqual(state, {"group": True, "host": True, "test": True, "trigger": True})

    def test_existing_zabbix_web_scenario_updates_without_hostid_and_preserves_step_ids(self):
        z = bootstrap.Zabbix("http://example.invalid/api")
        calls = []

        def fake_call(method, params=None):
            calls.append((method, params))
            if method == "hostgroup.get":
                return [{"groupid": "5"}]
            if method == "host.get":
                return [{"hostid": "9"}]
            if method == "httptest.get":
                return [{"httptestid": "2", "delay": "1m", "retries": "2", "steps": [
                    {"httpstepid": "11", "name": "Zabbix Web", "no": "1",
                     "url": "http://old-internal-web/", "status_codes": "200-399"},
                    {"httpstepid": "12", "name": "Grafana API", "no": "2",
                     "url": "http://grafana/api/health", "status_codes": "200"},
                ]}]
            if method == "httptest.update":
                return {"httptestids": ["2"]}
            if method == "trigger.get":
                return [{"triggerid": "3"}]
            raise AssertionError(method)

        z.call = fake_call
        z.ensure_health_checks("http://internal-web/", "http://grafana/api/health")
        updates = [args for method, args in calls if method == "httptest.update"]
        self.assertEqual(len(updates), 1)
        self.assertNotIn("hostid", updates[0])
        self.assertEqual(updates[0]["httptestid"], "2")
        self.assertEqual([s["httpstepid"] for s in updates[0]["steps"]], ["11", "12"])
        self.assertEqual(updates[0]["steps"][0]["url"], "http://internal-web/")

    def test_existing_zabbix_web_scenario_does_not_replace_unknown_steps(self):
        z = bootstrap.Zabbix("http://example.invalid/api")
        calls = []

        def fake_call(method, params=None):
            calls.append(method)
            if method == "hostgroup.get":
                return [{"groupid": "5"}]
            if method == "host.get":
                return [{"hostid": "9"}]
            if method == "httptest.get":
                return [{"httptestid": "2", "delay": "1m", "retries": "2", "steps": [
                    {"httpstepid": "11", "name": "Unexpected custom step", "no": "1",
                     "url": "http://custom/", "status_codes": "200"}
                ]}]
            raise AssertionError(method)

        z.call = fake_call
        with self.assertRaisesRegex(bootstrap.MonitoringError, "manual review"):
            z.ensure_health_checks("http://internal-web/", "http://grafana/api/health")
        self.assertNotIn("httptest.update", calls)


    def test_zabbix_frontend_scenario_and_trigger_are_idempotent(self):
        z = bootstrap.Zabbix("http://example.invalid/api")
        state = {"scenario": False, "trigger": False}
        calls = []

        def fake_call(method, params=None):
            calls.append((method, params))
            if method == "host.get":
                return [{"hostid": "9"}]
            if method == "httptest.get":
                if not state["scenario"]:
                    return []
                return [{
                    "httptestid": "20", "delay": "1m", "retries": "1",
                    "steps": [{
                        "httpstepid": "21", "name": "Nginx health", "no": "1",
                        "url": "http://frontend.example/health", "status_codes": "200-399",
                    }],
                }]
            if method == "httptest.create":
                state["scenario"] = True
                return {"httptestids": ["20"]}
            if method == "trigger.get":
                return [{"triggerid": "22"}] if state["trigger"] else []
            if method == "trigger.create":
                state["trigger"] = True
                return {"triggerids": ["22"]}
            raise AssertionError(method)

        z.call = fake_call
        for _ in range(2):
            z.ensure_frontend_health_check("http://frontend.example/health")
        methods = [method for method, _ in calls]
        self.assertEqual(methods.count("httptest.create"), 1)
        self.assertEqual(methods.count("trigger.create"), 1)
        self.assertEqual(state, {"scenario": True, "trigger": True})

    def test_zabbix_frontend_scenario_updates_url_and_preserves_step_id(self):
        z = bootstrap.Zabbix("http://example.invalid/api")
        calls = []

        def fake_call(method, params=None):
            calls.append((method, params))
            if method == "host.get":
                return [{"hostid": "9"}]
            if method == "httptest.get":
                return [{
                    "httptestid": "20", "delay": "1m", "retries": "1",
                    "steps": [{
                        "httpstepid": "21", "name": "Nginx health", "no": "1",
                        "url": "http://old.example/health", "status_codes": "200-399",
                    }],
                }]
            if method == "httptest.update":
                return {"httptestids": ["20"]}
            if method == "trigger.get":
                return [{"triggerid": "22"}]
            raise AssertionError(method)

        z.call = fake_call
        z.ensure_frontend_health_check("https://new.example/health")
        update = next(params for method, params in calls if method == "httptest.update")
        self.assertNotIn("hostid", update)
        self.assertEqual(update["steps"][0]["httpstepid"], "21")
        self.assertEqual(update["steps"][0]["url"], "https://new.example/health")

    def test_zabbix_frontend_scenario_rejects_unsafe_urls(self):
        z = bootstrap.Zabbix("http://example.invalid/api")
        for url in ("ftp://frontend.example/health", "http://user:pass@frontend.example/health",
                    "http://frontend.example/health?token=secret"):
            with self.subTest(url=url), self.assertRaises(bootstrap.MonitoringError):
                z.ensure_frontend_health_check(url)

    def test_zabbix_password_first_boot_is_rotated_once(self):
        z = bootstrap.Zabbix("http://example.invalid/api")
        password = "a-new-strong-password-1234567890"
        attempts = []
        calls = []
        def fake_login(value):
            attempts.append(value)
            if value == password and len(attempts) == 1:
                raise bootstrap.MonitoringError("not initialized")
            return "token"
        def fake_call(method, params=None):
            calls.append((method, params))
            if method == "user.get":
                return [{"userid": "1"}]
            if method == "user.update":
                self.assertEqual(params["current_passwd"], "zabbix")
                self.assertEqual(params["passwd"], password)
                return {"userids": ["1"]}
            raise AssertionError(method)
        z.login = fake_login
        z.call = fake_call
        z.authenticate(password, mode="fresh")
        self.assertEqual(attempts, [password, "zabbix", password])
        self.assertEqual([name for name, _ in calls], ["user.get", "user.update"])
        self.assertEqual(z.token, "token")

    def test_zabbix_legacy_credential_migrates_once_without_default_fallback(self):
        z = bootstrap.Zabbix("http://example.invalid/api")
        old_password = "legacy-existing-admin-password"
        new_password = "new-independent-admin-password-32-characters"
        attempts = []
        calls = []

        def fake_login(value):
            attempts.append(value)
            if value == old_password:
                return "legacy-token"
            if value == new_password:
                if attempts.count(new_password) == 1:
                    raise bootstrap.MonitoringError("not initialized")
                return "new-token"
            raise bootstrap.MonitoringError("wrong credential")

        def fake_call(method, params=None):
            calls.append((method, params))
            if method == "user.get":
                return [{"userid": "1"}]
            if method == "user.update":
                self.assertEqual(params["current_passwd"], old_password)
                self.assertEqual(params["passwd"], new_password)
                return {"userids": ["1"]}
            raise AssertionError(method)

        z.login = fake_login
        z.call = fake_call
        z.authenticate(new_password, mode="legacy", legacy_password=old_password)
        self.assertEqual(attempts, [new_password, old_password, new_password])
        self.assertEqual([name for name, _ in calls], ["user.get", "user.update"])
        self.assertEqual(z.token, "new-token")

    def test_zabbix_steady_mode_fails_closed_without_default_fallback(self):
        z = bootstrap.Zabbix("http://example.invalid/api")
        attempts = []
        def fake_login(value):
            attempts.append(value)
            raise bootstrap.MonitoringError("wrong credential")
        z.login = fake_login
        with self.assertRaisesRegex(bootstrap.MonitoringError, "steady mode"):
            z.authenticate("new-independent-admin-password-32-characters", mode="steady")
        self.assertEqual(attempts, ["new-independent-admin-password-32-characters"])

    def test_zabbix_login_never_reuses_old_authentication_token(self):
        z = bootstrap.Zabbix("http://zabbix.invalid/api_jsonrpc.php")
        z.token = "session-token-before-password-rotation"
        observed = []

        def fake_http_json(url, method="GET", data=None, auth=""):
            observed.append((url, method, data, auth))
            return {"jsonrpc": "2.0", "result": "new-session-token", "id": 1}

        with patch.object(bootstrap, "http_json", side_effect=fake_http_json):
            result = z.login("strong-example-password-not-logged")

        self.assertEqual(result, "new-session-token")
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0][3], "")
        self.assertEqual(observed[0][2]["method"], "user.login")
        self.assertEqual(z.token, "session-token-before-password-rotation")

    def test_wrong_zabbix_credentials_fail_without_resetting(self):
        z = bootstrap.Zabbix("http://example.invalid/api")
        with patch.object(z, "login", side_effect=bootstrap.MonitoringError("denied")):
            with self.assertRaisesRegex(bootstrap.MonitoringError, "steady mode"):
                z.authenticate("valid-length-password-987012345678901234567890")

    def test_grafana_zabbix_tls_disabled_preserves_loopback_default(self):
        self.assertIsNone(bootstrap.grafana_zabbix_tls_config({}))

    def test_grafana_zabbix_mtls_rejects_http_downgrade_before_reading_secrets(self):
        with self.assertRaisesRegex(bootstrap.MonitoringError, "HTTPS"):
            bootstrap.grafana_zabbix_tls_config({
                "NOVA_GRAFANA_ZABBIX_TLS_MODE": "mtls",
                "GRAFANA_ZABBIX_URL": "http://zabbix-web.monitoring.internal:8080/api_jsonrpc.php",
            })

    def test_grafana_zabbix_mtls_requires_private_dns(self):
        with self.assertRaisesRegex(bootstrap.MonitoringError, "private .internal"):
            bootstrap.grafana_zabbix_tls_config({
                "NOVA_GRAFANA_ZABBIX_TLS_MODE": "mtls",
                "GRAFANA_ZABBIX_URL": "https://zabbix.example.com/api_jsonrpc.php",
            })

    def test_grafana_zabbix_mtls_material_is_loaded_and_key_is_private(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ca = root / "ca.pem"
            cert = root / "client.pem"
            key = root / "client.key"
            ca.write_text("-----BEGIN CERTIFICATE-----\nsynthetic-ca\n-----END CERTIFICATE-----\n")
            cert.write_text("-----BEGIN CERTIFICATE-----\nsynthetic-client\n-----END CERTIFICATE-----\n")
            key.write_text("-----BEGIN PRIVATE KEY-----\nsynthetic-key\n-----END PRIVATE KEY-----\n")
            key.chmod(0o600)
            env = {
                "NOVA_GRAFANA_ZABBIX_TLS_MODE": "mtls",
                "GRAFANA_ZABBIX_URL": "https://zabbix-web.monitoring.internal:8443/api_jsonrpc.php",
                "NOVA_GRAFANA_ZABBIX_CA_FILE": str(ca),
                "NOVA_GRAFANA_ZABBIX_CLIENT_CERT_FILE": str(cert),
                "NOVA_GRAFANA_ZABBIX_CLIENT_KEY_FILE": str(key),
            }
            result = bootstrap.grafana_zabbix_tls_config(env)
            self.assertTrue(result["tlsAuth"])
            self.assertTrue(result["tlsAuthWithCACert"])
            self.assertFalse(result["tlsSkipVerify"])
            self.assertEqual(result["tlsCACert"], ca.read_text())
            self.assertEqual(result["tlsClientCert"], cert.read_text())
            self.assertEqual(result["tlsClientKey"], key.read_text())

            key.chmod(0o644)
            with self.assertRaisesRegex(bootstrap.MonitoringError, "key"):
                bootstrap.grafana_zabbix_tls_config(env)

    def test_grafana_configure_persists_mtls_in_secure_json_data(self):
        grafana = bootstrap.Grafana("http://grafana:3000", "admin-password")
        actions = []
        datasources = set()
        dashboards = set()

        def fake_call(path, method="GET", data=None):
            actions.append((path, method, data))
            if path == "/api/datasources/uid/nova-zabbix" and method == "GET":
                return {"uid": "nova-zabbix"} if "nova-zabbix" in datasources else None
            if path == "/api/datasources" and method == "POST":
                datasources.add(data["uid"])
                return {"datasource": {"uid": data["uid"]}}
            if path.startswith("/api/dashboards/uid/") and method == "GET":
                uid = path.rsplit("/", 1)[-1]
                return {"dashboard": {"uid": uid}} if uid in dashboards else None
            if path == "/api/dashboards/db" and method == "POST":
                dashboards.add(data["dashboard"]["uid"])
                return {"status": "success", "uid": data["dashboard"]["uid"]}
            return {"status": "ok"}

        grafana.call = fake_call
        tls = {
            "tlsCACert": "-----BEGIN CERTIFICATE-----\nca\n-----END CERTIFICATE-----",
            "tlsClientCert": "-----BEGIN CERTIFICATE-----\nclient\n-----END CERTIFICATE-----",
            "tlsClientKey": "-----BEGIN PRIVATE KEY-----\nkey\n-----END PRIVATE KEY-----",
        }
        grafana.configure(
            "https://zabbix-web.monitoring.internal:8443/api_jsonrpc.php",
            "independent-zabbix-password", "us-east-1", False,
            bootstrap.dashboards("c", "a", "b", "us-east-1", False), tls,
        )
        source = next(row[2] for row in actions if row[0] == "/api/datasources" and row[1] == "POST")
        self.assertTrue(source["jsonData"]["tlsAuth"])
        self.assertTrue(source["jsonData"]["tlsAuthWithCACert"])
        self.assertFalse(source["jsonData"]["tlsSkipVerify"])
        for key, value in tls.items():
            self.assertEqual(source["secureJsonData"][key], value)

    def test_grafana_sources_create_once_then_update(self):
        grafana = bootstrap.Grafana("http://grafana:3000", "admin-password")
        actions = []
        state = set()
        dashboards = set()
        def fake_call(path, method="GET", data=None):
            actions.append((path, method, data))
            if path.startswith("/api/datasources/uid/") and method == "GET":
                return {"uid": path.split("/")[-1]} if path.split("/")[-1] in state else None
            if path == "/api/datasources" and method == "POST":
                state.add(data["uid"])
            if path.startswith("/api/dashboards/uid/"):
                return {"dashboard": {"uid": path.split("/")[-1]}} if path.split("/")[-1] in dashboards else None
            if path == "/api/dashboards/db" and method == "POST":
                self.assertFalse(data["overwrite"])
                dashboards.add(data["dashboard"]["uid"])
            return {"status": "ok"}
        grafana.call = fake_call
        dash = bootstrap.dashboards("cluster", "app", "monitor", "us-east-1", True)
        for _ in range(2):
            grafana.configure("http://zabbix/api", "password-123456", "us-east-1", True, dash)
        self.assertEqual(state, {"nova-zabbix", "nova-cloudwatch"})
        self.assertEqual(len([a for a in actions if a[0] == "/api/datasources" and a[1] == "POST"]), 2)
        self.assertEqual(len([a for a in actions if a[1] == "PUT"]), 2)
        self.assertEqual(len([a for a in actions if a[0] == "/api/dashboards/db"]), 2)

    def test_missing_grafana_password_rejected(self):
        with self.assertRaises(bootstrap.MonitoringError):
            bootstrap.Grafana("http://grafana:3000", "")


if __name__ == "__main__":
    unittest.main()
