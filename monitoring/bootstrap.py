#!/usr/bin/env python3
"""Idempotent NOVA monitoring bootstrap. Stdlib only; no AWS keys or extra service."""
from __future__ import annotations

import base64
import json
import os
import ssl
import stat
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class MonitoringError(RuntimeError):
    pass


# Per-host TLS contexts keep each private client identity scoped to its endpoint.
HTTPS_CONTEXTS = {}


def http_json(url: str, method: str = "GET", data=None, auth: str = ""):
    payload = None if data is None else json.dumps(data).encode("utf-8")
    headers = {"Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if auth:
        headers["Authorization"] = auth
    try:
        parsed = urlsplit(url)
        context = HTTPS_CONTEXTS.get((parsed.hostname or "").lower()) if parsed.scheme == "https" else None
        request = Request(url, data=payload, headers=headers, method=method)
        options = {"context": context} if context is not None else {}
        with urlopen(request, timeout=8, **options) as r:
            raw = r.read()
            return json.loads(raw.decode("utf-8")) if raw else {}
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise MonitoringError(f"HTTP {exc.code} from {url.split('?')[0]}") from None
    except (URLError, TimeoutError, ValueError) as exc:
        raise MonitoringError(f"API unavailable at {url.split('?')[0]} ({type(exc).__name__})") from None


def retry(label, operation, attempts=72, delay=5):
    for number in range(attempts):
        try:
            result = operation()
            if result is not None:
                return result
        except MonitoringError:
            if number + 1 == attempts:
                raise
        if number + 1 < attempts:
            time.sleep(delay)
    raise MonitoringError(f"{label} did not become ready")


class Zabbix:
    def __init__(self, url):
        self.url = url
        self.token = ""

    def call(self, method, params=None, token=None):
        headers = f"Bearer {token}" if token else (f"Bearer {self.token}" if self.token else "")
        response = http_json(
            self.url, "POST",
            {"jsonrpc": "2.0", "method": method, "params": params or {}, "id": 1},
            headers,
        )
        if not response or "error" in response:
            error = (response or {}).get("error", {})
            # Never print auth values, request bodies or Zabbix error data.
            raise MonitoringError(f"Zabbix API {method} returned an error ({error.get('code', 'unknown')})")
        return response["result"]

    def login(self, password):
        # Zabbix user.login is an unauthenticated API method. In particular,
        # a password rotation must not reuse the pre-rotation bearer token.
        # That token is still in self.token until authenticate() assigns the
        # freshly issued session, so bypass self.call() for this one method.
        response = http_json(
            self.url, "POST",
            {"jsonrpc": "2.0", "method": "user.login",
             "params": {"username": "Admin", "password": password}, "id": 1},
        )
        if not response or "error" in response or not isinstance(response.get("result"), str):
            error = (response or {}).get("error", {})
            raise MonitoringError(
                f"Zabbix API user.login returned an error ({error.get('code', 'unknown')})"
            )
        return response["result"]

    def authenticate(self, password, mode="steady", legacy_password=None):
        if not password or len(password) < 32:
            raise MonitoringError("ZABBIX_PASSWORD must contain at least 32 characters")
        if mode not in {"fresh", "legacy", "steady"}:
            raise MonitoringError("ZABBIX_PASSWORD_MODE must be fresh, legacy or steady")
        if mode == "legacy":
            if not legacy_password or len(legacy_password) < 12 or legacy_password == password:
                raise MonitoringError("Legacy Zabbix rotation requires a distinct existing credential")
        elif legacy_password is not None:
            raise MonitoringError("ZABBIX_LEGACY_PASSWORD is allowed only in legacy mode")

        try:
            self.token = self.login(password)
            return
        except MonitoringError:
            pass

        if mode == "legacy":
            # This path is an explicit one-deployment migration. Never fall back
            # to the image default if the supplied existing credential fails.
            try:
                old_token = self.login(legacy_password)
            except MonitoringError as exc:
                raise MonitoringError(
                    "Zabbix legacy credential did not authenticate; migration stopped without changing the account."
                ) from exc
            self.token = old_token
            current_password = legacy_password
            status = "legacy Admin credential migrated"
        elif mode == "fresh":
            # Only an explicitly declared fresh sandbox may use the image default.
            try:
                self.token = self.login("zabbix")
            except MonitoringError as exc:
                raise MonitoringError(
                    "Fresh Zabbix Admin credentials do not match the image default; use legacy migration mode."
                ) from exc
            current_password = "zabbix"
            status = "initial Admin credential initialized"
        else:
            raise MonitoringError(
                "Zabbix Admin credential mismatch in steady mode; automatic default-password fallback is disabled."
            )

        users = self.call("user.get", {"filter": {"username": ["Admin"]}, "output": ["userid"]})
        if len(users) != 1:
            raise MonitoringError("Cannot uniquely identify Zabbix Admin")
        self.call("user.update", {
            "userid": users[0]["userid"],
            "current_passwd": current_password,
            "passwd": password,
        })
        self.token = self.login(password)
        print("Zabbix: " + status)

    def ensure_health_checks(self, web_url, grafana_health_url):
        groups = self.call("hostgroup.get", {"filter": {"name": ["NOVA Monitoring"]}, "output": ["groupid"]})
        group_id = (groups[0]["groupid"] if groups else self.call(
            "hostgroup.create", {"name": "NOVA Monitoring"}
        )["groupids"][0])
        hosts = self.call("host.get", {"filter": {"host": ["NOVA-Monitoring"]}, "output": ["hostid"]})
        host_id = (hosts[0]["hostid"] if hosts else self.call(
            "host.create",
            {"host": "NOVA-Monitoring", "name": "NOVA Internal Services",
             "groups": [{"groupid": group_id}], "tags": [{"tag": "managed-by", "value": "nova"}]},
        )["hostids"][0])

        scenario = "NOVA internal health"
        existing = self.call("httptest.get", {
            "hostids": [host_id], "filter": {"name": [scenario]},
            "output": ["httptestid", "delay", "retries"],
            "selectSteps": ["httpstepid", "name", "no", "url", "status_codes"],
        })
        steps = [
            {"name": "Zabbix Web", "no": 1, "url": web_url, "status_codes": "200-399"},
            {"name": "Grafana API", "no": 2, "url": grafana_health_url, "status_codes": "200"},
        ]
        if existing:
            if len(existing) != 1:
                raise MonitoringError("Cannot uniquely identify NOVA Zabbix web scenario")
            current = existing[0]
            current_steps = current.get("steps")
            if not isinstance(current_steps, list) or len(current_steps) != len(steps):
                raise MonitoringError("Existing NOVA web scenario steps require manual review")
            by_name = {s.get("name"): s for s in current_steps}
            if len(by_name) != len(steps) or set(by_name) != {s["name"] for s in steps}:
                raise MonitoringError("Existing NOVA web scenario step names require manual review")
            if any(not by_name[s["name"]].get("httpstepid") for s in steps):
                raise MonitoringError("Existing NOVA web scenario has missing step IDs")

            changed_steps = any(
                any(str(by_name[s["name"]].get(k)) != str(s[k])
                    for k in ("no", "url", "status_codes"))
                for s in steps
            )
            changed_options = (
                str(current.get("delay")) != "1m"
                or str(current.get("retries")) != "2"
            )
            if changed_steps or changed_options:
                # httptest.update does NOT accept hostid. Replacing steps without
                # their httpstepid can destroy/recreate Zabbix step metrics.
                update = {"httptestid": current["httptestid"]}
                if changed_options:
                    update.update({"delay": "1m", "retries": 2})
                if changed_steps:
                    update["steps"] = [
                        {**s, "httpstepid": by_name[s["name"]]["httpstepid"]}
                        for s in steps
                    ]
                self.call("httptest.update", update)
            else:
                print("Zabbix: existing HTTP scenario already configured")
        else:
            self.call("httptest.create", {
                "name": scenario, "hostid": host_id, "delay": "1m",
                "retries": 2, "steps": steps,
            })

        description = "NOVA internal HTTP monitoring failed"
        triggers = self.call("trigger.get", {
            "hostids": [host_id], "filter": {"description": [description]}, "output": ["triggerid"]
        })
        if not triggers:
            self.call("trigger.create", {
                "description": description,
                "expression": f"last(/NOVA-Monitoring/web.test.fail[{scenario}])>0",
                "priority": 4,
            })
        print("Zabbix: host, HTTP scenario and failure trigger configured")

    def ensure_frontend_health_check(self, frontend_url):
        parsed = urlsplit(frontend_url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise MonitoringError("NOVA_FRONTEND_CHECK_URL must be a public HTTP(S) health URL without credentials or query")
        try:
            port = parsed.port
        except ValueError:
            raise MonitoringError("NOVA_FRONTEND_CHECK_URL contains an invalid port") from None
        if port is not None and not 1 <= port <= 65535:
            raise MonitoringError("NOVA_FRONTEND_CHECK_URL contains an invalid port")

        hosts = self.call("host.get", {
            "filter": {"host": ["NOVA-Monitoring"]}, "output": ["hostid"]
        })
        if len(hosts) != 1:
            raise MonitoringError("Cannot uniquely identify NOVA-Monitoring host for frontend checks")
        host_id = hosts[0]["hostid"]
        scenario = "NOVA frontend availability"
        step_name = "Nginx health"
        steps = [{
            "name": step_name, "no": 1, "url": frontend_url,
            "status_codes": "200-399",
        }]
        existing = self.call("httptest.get", {
            "hostids": [host_id], "filter": {"name": [scenario]},
            "output": ["httptestid", "delay", "retries"],
            "selectSteps": ["httpstepid", "name", "no", "url", "status_codes"],
        })
        if existing:
            if len(existing) != 1:
                raise MonitoringError("Cannot uniquely identify NOVA frontend availability scenario")
            current = existing[0]
            current_steps = current.get("steps")
            if not isinstance(current_steps, list) or len(current_steps) != 1:
                raise MonitoringError("Existing NOVA frontend scenario requires manual review")
            step = current_steps[0]
            if step.get("name") != step_name or not step.get("httpstepid"):
                raise MonitoringError("Existing NOVA frontend scenario step requires manual review")
            changed_step = any(
                str(step.get(key)) != str(value)
                for key, value in steps[0].items() if key != "name"
            )
            changed_options = str(current.get("delay")) != "1m" or str(current.get("retries")) != "1"
            if changed_step or changed_options:
                update = {"httptestid": current["httptestid"]}
                if changed_options:
                    update.update({"delay": "1m", "retries": 1})
                if changed_step:
                    update["steps"] = [{**steps[0], "httpstepid": step["httpstepid"]}]
                self.call("httptest.update", update)
            else:
                print("Zabbix: frontend availability scenario already configured")
        else:
            self.call("httptest.create", {
                "name": scenario, "hostid": host_id, "delay": "1m",
                "retries": 1, "steps": steps,
            })

        description = "NOVA frontend unavailable"
        triggers = self.call("trigger.get", {
            "hostids": [host_id], "filter": {"description": [description]},
            "output": ["triggerid"],
        })
        if not triggers:
            self.call("trigger.create", {
                "description": description,
                "expression": f"last(/NOVA-Monitoring/web.test.fail[{scenario}])>0",
                "priority": 4,
            })
        print("Zabbix: frontend HTTP scenario and recovery trigger configured")


def frontend_availability_dashboard():
    datasource = {"type": "alexanderzobnin-zabbix-datasource", "uid": "nova-zabbix"}
    target_base = {
        "refId": "A", "mode": 0,
        "group": {"filter": "NOVA Monitoring"},
        "host": {"filter": "NOVA-Monitoring"},
        "functions": [], "options": {"showDisabledItems": False},
    }
    return {
        "uid": "nova-frontend-availability",
        "title": "NOVA | Frontend Availability",
        "tags": ["nova", "managed", "availability"],
        "timezone": "browser", "schemaVersion": 39, "refresh": "1m",
        "time": {"from": "now-24h", "to": "now"},
        "annotations": {"list": []}, "editable": True,
        "description": "Live Nginx availability from the Zabbix HTTP scenario. Email problem and recovery notices are sent by the AWS CloudWatch alarm through SNS.",
        "panels": [
            {
                "id": 1, "title": "Nginx status", "type": "stat",
                "gridPos": {"h": 8, "w": 8, "x": 0, "y": 0},
                "datasource": datasource,
                "fieldConfig": {"defaults": {
                    "noValue": "Sem dados",
                    "thresholds": {"mode": "absolute", "steps": [
                        {"color": "green", "value": None}, {"color": "red", "value": 1}
                    ]},
                    "mappings": [{"type": "value", "options": {
                        "0": {"text": "UP", "color": "green"},
                        "1": {"text": "DOWN", "color": "red"},
                    }}],
                }, "overrides": []},
                "options": {
                    "reduceOptions": {"values": False, "calcs": ["lastNotNull"], "fields": ""},
                    "orientation": "auto", "textMode": "value", "colorMode": "background",
                    "graphMode": "none", "justifyMode": "center", "wideLayout": True,
                },
                "targets": [{**target_base, "item": {"filter": "Failed step of scenario NOVA frontend availability"}}],
            },
            {
                "id": 2, "title": "Nginx response time", "type": "timeseries",
                "gridPos": {"h": 8, "w": 16, "x": 8, "y": 0},
                "datasource": datasource,
                "fieldConfig": {"defaults": {"unit": "s", "noValue": "Sem dados"}, "overrides": []},
                "options": {"legend": {"displayMode": "table", "placement": "bottom"}},
                "targets": [{**target_base, "item": {"filter": "Response time for step Nginx health of scenario NOVA frontend availability"}}],
            },
            {
                "id": 3, "title": "Indisponibilidade | histórico", "type": "timeseries",
                "gridPos": {"h": 8, "w": 24, "x": 0, "y": 8},
                "datasource": datasource,
                "fieldConfig": {"defaults": {
                    "unit": "short", "noValue": "Sem dados",
                    "thresholds": {"mode": "absolute", "steps": [
                        {"color": "green", "value": None}, {"color": "red", "value": 1}
                    ]},
                }, "overrides": []},
                "options": {"legend": {"displayMode": "list", "placement": "bottom"}},
                "targets": [{**target_base, "item": {"filter": "Failed step of scenario NOVA frontend availability"}}],
            },
            {
                "id": 4, "title": "Notificações", "type": "text",
                "gridPos": {"h": 4, "w": 24, "x": 0, "y": 16},
                "options": {"mode": "markdown", "content": "**Alertas de queda e recuperação:** CloudWatch monitora HealthyHostCount do target group do frontend. O SNS envia e-mail nos estados ALARM e OK. A inscrição do destinatário precisa ser confirmada pelo link recebido por e-mail."},
            },
        ],
    }


def cloudwatch_panel(panel_id, title, namespace, metric, dimensions, y, region, unit="short"):
    return {
        "id": panel_id, "title": title, "type": "timeseries",
        "gridPos": {"h": 8, "w": 12, "x": (panel_id - 1) % 2 * 12, "y": y},
        "datasource": {"type": "cloudwatch", "uid": "nova-cloudwatch"},
        "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
        "options": {"legend": {"displayMode": "table", "placement": "bottom"}},
        "targets": [{
            "refId": "A", "queryMode": "Metrics", "metricQueryType": 0,
            "metricEditorMode": 0, "id": f"m{panel_id}",
            "namespace": namespace, "metricName": metric, "dimensions": dimensions,
            "region": region, "statistic": "Average", "period": "300", "matchExact": True,
        }],
    }


def dashboards(cluster, app_db, monitoring_db, region, cloudwatch):
    base = {
        "uid": "nova-monitoring", "title": "NOVA | Monitoring",
        "tags": ["nova", "managed"], "timezone": "browser", "schemaVersion": 39,
        "refresh": "1m", "time": {"from": "now-6h", "to": "now"},
        "annotations": {"list": []}, "editable": True,
        "panels": [
            {"id": 1, "title": "Zabbix HTTP health failures", "type": "timeseries",
             "gridPos": {"h": 8, "w": 12, "x": 0, "y": 0},
             "datasource": {"type": "alexanderzobnin-zabbix-datasource", "uid": "nova-zabbix"},
             "fieldConfig": {"defaults": {"unit": "short"}, "overrides": []},
             "targets": [{
                 "refId": "A", "mode": 0,
                 "group": {"filter": "NOVA Monitoring"},
                 "host": {"filter": "NOVA-Monitoring"},
                 # Match Zabbix 7.4 auto-generated DISPLAY NAMES exactly.
                 # Avoid regex filters: recent Grafana Zabbix plugin item-picker
                 # versions can fail to resolve regex-backed item selections.
                 # Zabbix 7.4 no longer exposes legacy "applications".
                 "item": {"filter": "Failed step of scenario NOVA internal health"},
                 "functions": [], "options": {"showDisabledItems": False},
             }]},
            {"id": 2, "title": "Zabbix HTTP response time", "type": "timeseries",
             "gridPos": {"h": 8, "w": 12, "x": 12, "y": 0},
             "datasource": {"type": "alexanderzobnin-zabbix-datasource", "uid": "nova-zabbix"},
             "fieldConfig": {"defaults": {"unit": "s"}, "overrides": []},
             "targets": [{
                 "refId": "A", "mode": 0,
                 "group": {"filter": "NOVA Monitoring"},
                 "host": {"filter": "NOVA-Monitoring"},
                 "item": {"filter": "Response time for step Grafana API of scenario NOVA internal health"},
                 "functions": [], "options": {"showDisabledItems": False},
             }]},
        ],
    }
    if cloudwatch:
        panels = [
            ("Backend CPU", "AWS/ECS", "CPUUtilization",
             {"ClusterName": cluster, "ServiceName": cluster.replace("-cluster", "-backend")}, "%"),
            ("Backend memory", "AWS/ECS", "MemoryUtilization",
             {"ClusterName": cluster, "ServiceName": cluster.replace("-cluster", "-backend")}, "%"),
            ("Frontend CPU", "AWS/ECS", "CPUUtilization",
             {"ClusterName": cluster, "ServiceName": cluster.replace("-cluster", "-frontend")}, "%"),
            ("Monitoring CPU", "AWS/ECS", "CPUUtilization",
             {"ClusterName": cluster, "ServiceName": cluster.replace("-cluster", "-monitoring")}, "%"),
            ("Application DB connections", "AWS/RDS", "DatabaseConnections",
             {"DBInstanceIdentifier": app_db}, "short"),
            ("Monitoring DB connections", "AWS/RDS", "DatabaseConnections",
             {"DBInstanceIdentifier": monitoring_db}, "short"),
        ]
        for n, (name, namespace, metric, dimensions, unit) in enumerate(panels, start=3):
            base["panels"].append(cloudwatch_panel(
                n, name, namespace, metric, dimensions, (n - 3) // 2 * 8 + 8, region, unit
            ))
    # Keep stable panel IDs and data queries; upgrade the two core dashboards.
    availability = frontend_availability_dashboard()
    for dashboard in (base, availability):
        dashboard["tags"].append("nova-v2")
        dashboard["graphTooltip"] = 1
        dashboard["links"] = [{"title": "Navegação NOVA", "type": "dashboards",
                               "tags": ["nova"], "asDropdown": True, "keepTime": True}]
        for panel in dashboard["panels"]:
            if panel["type"] == "text":
                continue
            defaults = panel["fieldConfig"]["defaults"]
            defaults.setdefault("noValue", "Sem dados")
            if panel["type"] == "timeseries":
                defaults["custom"] = {"drawStyle": "line", "lineWidth": 2,
                                      "fillOpacity": 10, "showPoints": "never", "spanNulls": False}
                panel["options"] = {"legend": {"showLegend": True, "displayMode": "table",
                                               "placement": "bottom", "calcs": ["lastNotNull", "max"]},
                                    "tooltip": {"mode": "multi", "sort": "desc"}}
    first = base["panels"][0]
    first["type"] = "stat"
    first["fieldConfig"]["defaults"].pop("custom", None)
    first["fieldConfig"]["defaults"]["mappings"] = [{"type": "value", "options": {
        "0": {"text": "OK", "color": "green"}}}]
    first["options"] = {"reduceOptions": {"values": False, "calcs": ["lastNotNull"], "fields": ""},
                        "colorMode": "value", "graphMode": "area", "textMode": "value"}
    return [base, availability]


class Grafana:
    def __init__(self, url, password):
        if not password:
            raise MonitoringError("GRAFANA_PASSWORD required")
        self.url = url.rstrip("/")
        self.auth = "Basic " + base64.b64encode(
            ("admin:" + password).encode("utf-8")
        ).decode("ascii")

    def call(self, path, method="GET", data=None):
        return http_json(self.url + path, method, data, self.auth)

    def ensure_dashboard(self, dashboard, folder_uid=None):
        """Create missing dashboards only; preserve operator edits and folders."""
        path = "/api/dashboards/uid/" + dashboard["uid"]
        if self.call(path) is not None:
            return False
        payload = {"dashboard": dashboard, "overwrite": False, "message": "NOVA provisioning"}
        if folder_uid:
            payload["folderUid"] = folder_uid
        result = self.call("/api/dashboards/db", "POST", payload)
        if result is None:
            raise MonitoringError("Grafana dashboard create returned no result")
        retry("Grafana dashboard readback", lambda: self.call(path), attempts=12, delay=2)
        return True

    def configure(self, zabbix_url, zabbix_password, region, enable_cloudwatch, dashboards_data, zabbix_client_tls=None):
        plugin = "/api/plugins/alexanderzobnin-zabbix-app/settings"
        # The plugin is installed from GF_PLUGINS_PREINSTALL, but app plugins
        # require a separate enable action.
        retry("Zabbix Grafana app", lambda: self.call(plugin, "POST", {"enabled": True}),
              attempts=48, delay=5)
        zabbix_source = {
            "uid": "nova-zabbix", "name": "NOVA Zabbix",
            "type": "alexanderzobnin-zabbix-datasource",
            "url": zabbix_url, "access": "proxy", "isDefault": True,
            "jsonData": {"authType": "userLogin", "username": "Admin",
                         "trends": True, "trendsFrom": "7d", "trendsRange": "4d",
                         "dbConnectionEnable": False},
            "secureJsonData": {"password": zabbix_password},
        }
        if zabbix_client_tls is not None:
            required_tls = {"tlsCACert", "tlsClientCert", "tlsClientKey"}
            if (not required_tls.issubset(zabbix_client_tls)
                    or any(not isinstance(zabbix_client_tls[key], str) or not zabbix_client_tls[key]
                           for key in required_tls)):
                raise MonitoringError("Grafana Zabbix datasource mTLS material is incomplete")
            zabbix_source["jsonData"].update({
                "tlsAuth": True,
                "tlsAuthWithCACert": True,
                "tlsSkipVerify": False,
            })
            zabbix_source["secureJsonData"].update({
                key: zabbix_client_tls[key] for key in required_tls
            })
        sources = [zabbix_source]
        if enable_cloudwatch:
            sources.append({
                "uid": "nova-cloudwatch", "name": "NOVA CloudWatch", "type": "cloudwatch",
                "access": "proxy", "isDefault": False,
                "jsonData": {"authType": "default", "defaultRegion": region},
            })
        for source in sources:
            existing = self.call("/api/datasources/uid/" + source["uid"])
            if existing is None:
                self.call("/api/datasources", "POST", source)
            else:
                self.call("/api/datasources/uid/" + source["uid"], "PUT", source)
        for dashboard in dashboards_data:
            self.ensure_dashboard(dashboard)
        print(f"Grafana: {len(sources)} data source(s) and {len(dashboards_data)} dashboard(s) configured")


def _validate_private_https_url(url, label):
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise MonitoringError(f"{label} URL is invalid ({type(exc).__name__})") from None
    host = (parsed.hostname or "").lower()
    if (parsed.scheme != "https" or not host.endswith(".internal")
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)):
        raise MonitoringError(f"{label} must use HTTPS on a private .internal DNS name")
    return host


def _read_tls_material(path, label, marker, private=False):
    try:
        candidate = Path(path)
        if (not candidate.is_absolute() or candidate.is_symlink()
                or not candidate.is_file()):
            raise ValueError("not a regular absolute file")
        metadata = candidate.stat()
        if metadata.st_size < 32 or metadata.st_size > 65536:
            raise ValueError("unexpected file size")
        if private and stat.S_IMODE(metadata.st_mode) & 0o077:
            raise ValueError("private key permissions are too broad")
        content = candidate.read_text(encoding="ascii")
        if marker not in content:
            raise ValueError("unexpected PEM content")
        return content
    except (OSError, UnicodeError, ValueError):
        raise MonitoringError(f"{label} TLS material is missing, unsafe or invalid") from None


def register_https_client(host, ca_path, cert_path, key_path):
    """Register a verified mTLS client context for one private service host."""
    normalized = (host or "").lower()
    if (not normalized.endswith(".internal") or len(normalized) > 253
            or any(char in normalized for char in "/:@\\\\") ):
        raise MonitoringError("mTLS client host must be a private .internal DNS name")
    ca = _read_tls_material(ca_path, "mTLS CA", "-----BEGIN CERTIFICATE-----")
    cert = _read_tls_material(cert_path, "mTLS client certificate", "-----BEGIN CERTIFICATE-----")
    key = _read_tls_material(key_path, "mTLS client key", "PRIVATE KEY-----", private=True)
    # Re-check paths through OpenSSL's loader so malformed certificates, keys,
    # and mismatched certificate/key pairs fail before any API request.
    try:
        context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=ca_path)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certfile=cert_path, keyfile=key_path)
    except (OSError, ssl.SSLError, ValueError):
        raise MonitoringError("mTLS client identity is invalid or unreadable") from None
    HTTPS_CONTEXTS[normalized] = context
    return context


def grafana_zabbix_tls_config(env):
    """Return datasource mTLS settings only for an explicitly enabled private HTTPS endpoint."""
    mode = env.get("NOVA_GRAFANA_ZABBIX_TLS_MODE", "disabled")
    if mode == "disabled":
        return None
    if mode != "mtls":
        raise MonitoringError("NOVA_GRAFANA_ZABBIX_TLS_MODE must be disabled or mtls")
    url = env.get("GRAFANA_ZABBIX_URL", env.get("ZABBIX_URL", ""))
    _validate_private_https_url(url, "Grafana Zabbix datasource")
    ca = _read_tls_material(env.get("NOVA_GRAFANA_ZABBIX_CA_FILE", ""),
                            "Grafana Zabbix CA", "-----BEGIN CERTIFICATE-----")
    cert = _read_tls_material(env.get("NOVA_GRAFANA_ZABBIX_CLIENT_CERT_FILE", ""),
                              "Grafana Zabbix client certificate", "-----BEGIN CERTIFICATE-----")
    key = _read_tls_material(env.get("NOVA_GRAFANA_ZABBIX_CLIENT_KEY_FILE", ""),
                             "Grafana Zabbix client key", "PRIVATE KEY-----", private=True)
    return {
        "tlsAuth": True,
        "tlsAuthWithCACert": True,
        "tlsSkipVerify": False,
        "tlsCACert": ca,
        "tlsClientCert": cert,
        "tlsClientKey": key,
    }


def resolve_zabbix_password(env):
    # No password derivation or Grafana credential reuse: the API credential
    # must arrive explicitly from the selected Secrets Manager version.
    password = env.get("ZABBIX_PASSWORD")
    if not password or len(password) < 32:
        raise MonitoringError("ZABBIX_PASSWORD missing or shorter than 32 characters")
    return password


def run():
    grafana_password = os.environ["GRAFANA_PASSWORD"]
    zabbix_password = resolve_zabbix_password(os.environ)
    grafana_url = os.environ["GRAFANA_URL"].rstrip("/")
    zabbix_url = os.environ["ZABBIX_URL"]
    grafana_zabbix_url = os.getenv("GRAFANA_ZABBIX_URL", zabbix_url)
    grafana_zabbix_tls = grafana_zabbix_tls_config(os.environ)
    if os.getenv("NOVA_SPLIT_MTLS_ENABLED", "false").lower() == "true":
        # bootstrap.py runs as a separate process before collector.py; register
        # the API client contexts here as well as in the later collector loop.
        for component in ("ZABBIX_WEB", "GRAFANA_PROXY"):
            register_https_client(
                os.environ[f"NOVA_COLLECTOR_{component}_TLS_HOST"],
                os.environ[f"NOVA_COLLECTOR_{component}_TLS_CA_FILE"],
                os.environ[f"NOVA_COLLECTOR_{component}_TLS_CERT_FILE"],
                os.environ[f"NOVA_COLLECTOR_{component}_TLS_KEY_FILE"],
            )
    region = os.getenv("AWS_REGION", "us-east-1")
    cloudwatch = os.getenv("MONITOR_CLOUDWATCH", "false").lower() == "true"

    zabbix = Zabbix(zabbix_url)
    retry("Zabbix API", lambda: zabbix.call("apiinfo.version"))
    zabbix.authenticate(
        zabbix_password,
        os.getenv("ZABBIX_PASSWORD_MODE", "steady"),
        os.environ.get("ZABBIX_LEGACY_PASSWORD"),
    )
    retry("Grafana HTTP health", lambda: http_json(grafana_url + "/api/health"))
    zabbix.ensure_health_checks(
        os.environ["ZABBIX_WEB_CHECK_URL"], os.environ["GRAFANA_HEALTH_CHECK_URL"]
    )
    frontend_check_url = os.getenv("NOVA_FRONTEND_CHECK_URL", "").strip()
    if frontend_check_url:
        zabbix.ensure_frontend_health_check(frontend_check_url)
    grafana = Grafana(grafana_url, grafana_password)
    grafana.configure(
        grafana_zabbix_url, zabbix_password, region, cloudwatch, dashboards(
            os.getenv("NOVA_CLUSTER", "cloudstart-dev-cluster"),
            os.getenv("NOVA_APPLICATION_DB", "cloudstart-dev-db"),
            os.getenv("NOVA_MONITORING_DB", "cloudstart-dev-monitoring-db"),
            region, cloudwatch,
        ),
        zabbix_client_tls=grafana_zabbix_tls,
    )
    print("NOVA monitoring bootstrap complete")


if __name__ == "__main__":
    try:
        run()
    except (MonitoringError, KeyError) as exc:
        print(f"MONITORING BOOTSTRAP FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
