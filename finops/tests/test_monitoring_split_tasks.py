"""Offline acceptance contracts for isolated monitoring task definitions."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


class MonitoringSplitTaskDefinitionTests(unittest.TestCase):
    def setUp(self):
        self.tf = (ROOT / "monitoring_split_tasks.tf").read_text()
        self.identity = (ROOT / "monitoring_split_identity.tf").read_text()
        self.network = (ROOT / "monitoring_split_network.tf").read_text()

    def test_registration_is_opt_in_and_definitions_only(self):
        self.assertIn('variable "monitoring_split_task_definitions_candidate"', self.tf)
        self.assertIn("default     = false", self.tf)
        self.assertIn('resource "aws_ecs_task_definition" "monitoring_split"', self.tf)
        self.assertIn("for_each = var.monitoring_split_task_definitions_candidate ? toset(", self.tf)
        self.assertNotIn("monitoring_split_task_specs = var.monitoring_split_task_definitions_candidate ? {", self.tf)
        self.assertNotIn('resource "aws_ecs_service"', self.tf)
        self.assertNotIn("aws_ecs_run_task", self.tf)
        self.assertNotIn("run-task", self.tf.lower())

    def test_each_component_uses_its_own_execution_and_task_role(self):
        self.assertIn('aws_iam_role.monitoring_split_execution[each.key].arn', self.tf)
        self.assertIn('aws_iam_role.monitoring_split_task[each.key].arn', self.tf)
        for name in ['zabbix-server', 'zabbix-web', 'grafana', 'collector']:
            self.assertIn(name + ' = {', self.tf)

    def test_isolated_terraform_workspace_stages_materializer_source(self):
        script = (ROOT / "scripts/terraform-validate.sh").read_text()
        self.assertIn('Path("monitoring/tls_materialize.py")', script)
        self.assertIn('Path("monitoring/bootstrap.py")', script)
        self.assertIn('Path("monitoring/collector.py")', script)

    def test_tls_materializer_runs_before_each_application_and_volumes_are_read_only(self):
        self.assertIn("python3.12 -c", self.tf)
        self.assertIn('condition = "SUCCESS"', self.tf)
        self.assertIn('readOnly = true', self.tf)
        self.assertIn("NOVA_TLS_PROFILES", self.tf)
        self.assertIn("grafana-proxy-server", self.tf)
        self.assertIn("collector-zabbix-web-client", self.tf)

    def test_task_definition_payload_has_conservative_ecs_size_guard(self):
        self.assertIn("length(jsonencode(local.monitoring_split_task_specs[each.key].containers)) <= 60000", self.tf)
        self.assertIn("conservative 60,000-character ECS payload budget", self.tf)

    def test_zabbix_wrapper_volume_paths_are_all_registered(self):
        server = self.tf.split('zabbix-server = {', 1)[1].split('zabbix-web = {', 1)[0]
        web = self.tf.split('zabbix-web = {', 1)[1].split('grafana = {', 1)[0]
        for path in ["/etc/zabbix", "/run/zabbix", "/var/lib/zabbix", "/tmp"]:
            self.assertIn(path, server)
        self.assertIn('"directory": "/run/zabbix/tls"', (ROOT / "monitoring/tls_materialize.py").read_text())
        mount_paths = re.findall(r'containerPath = "([^"]+)"', server)
        self.assertFalse(any(
            parent != child and child.startswith(parent.rstrip("/") + "/")
            for parent in mount_paths for child in mount_paths
        ), "ECS container mount paths must not overlap")
        for path in ["/etc/zabbix", "/etc/nginx", "/etc/ssl/nginx", "/var/lib/nginx",
                     "/var/lib/php/session", "/run", "/tmp"]:
            self.assertIn(path, web)

    def test_health_check_http_paths_are_restricted_to_zabbix_server(self):
        collector = self.tf.split('collector = {', 1)[1]
        self.assertIn('http://zabbix-web.${local.monitoring_split_namespace}:8080/', collector)
        self.assertIn('http://grafana.${local.monitoring_split_namespace}:${var.grafana_container_port}', collector)

    def test_privileged_materializer_and_application_uids_are_explicit(self):
        self.assertEqual(len(re.findall(r'user\s*=\s*"0:0"', self.tf)), 4)
        server = self.tf.split('zabbix-server = {', 1)[1].split('zabbix-web = {', 1)[0]
        web = self.tf.split('zabbix-web = {', 1)[1].split('grafana = {', 1)[0]
        grafana = self.tf.split('grafana = {', 1)[1].split('collector = {', 1)[0]
        self.assertRegex(server, r'name\s+= "zabbix-server"[\s\S]*?user\s+= "1997:1995"')
        self.assertRegex(web, r'name\s+= "zabbix-web"[\s\S]*?user\s+= "1997:1995"')
        self.assertRegex(grafana, r'name\s+= "grafana"[\s\S]*?user\s+= "472:0"')

    def test_materializers_prepare_data_and_tmp_volume_ownership(self):
        server = self.tf.split('zabbix-server = {', 1)[1].split('zabbix-web = {', 1)[0]
        web = self.tf.split('zabbix-web = {', 1)[1].split('grafana = {', 1)[0]
        grafana = self.tf.split('grafana = {', 1)[1].split('collector = {', 1)[0]
        collector = self.tf.split('collector = {', 1)[1].split('} : {}', 1)[0]
        self.assertIn("chown -R 1997:1995 /var/lib/zabbix /tmp", server)
        self.assertIn("chown -R 1997:1995 /var/lib/nginx /var/lib/php/session /tmp", web)
        self.assertIn("chown -R 472:0 /var/lib/grafana /tmp", grafana)
        self.assertIn("chown -R 10001:10001 /tmp", collector)
        self.assertIn("chown -R nginx:nginx /var/cache/nginx", grafana)

    def test_runtime_image_has_boto3_and_is_immutable(self):
        self.assertIn("public.ecr.aws/lambda/python@sha256", self.tf)
        self.assertNotIn("pip install", self.tf)
        self.assertIn("gzip.decompress(base64.b64decode", self.tf)
        self.assertIn("python3.12 -c", self.tf)
        self.assertNotIn("python /tmp/", self.tf)
        self.assertNotIn("gzip -dc", self.tf)

    def test_grafana_ingress_is_fronted_by_mtls_nginx_proxy(self):
        self.assertIn("ssl_verify_client on;", self.tf)
        self.assertIn("ssl_client_certificate", self.tf)
        self.assertIn("proxy_pass http://127.0.0.1:${var.grafana_container_port}/grafana/;", self.tf)
        self.assertIn("grafana-mtls-proxy", self.tf)
        self.assertIn('containerPort = 8443', self.tf)

    def test_frontend_client_and_server_certificate_dns_are_separate(self):
        server = self.tf.split('zabbix-server = {', 1)[1].split('zabbix-web = {', 1)[0]
        web = self.tf.split('zabbix-web = {', 1)[1].split('grafana = {', 1)[0]
        self.assertIn("ZBX_TLSFRONTENDCERTISSUER", server)
        self.assertIn("var.monitoring_split_zabbix_web_client_issuer", server)
        self.assertIn("ZBX_SERVER_TLS_CERT_ISSUER", web)
        self.assertIn("var.monitoring_split_zabbix_server_cert_issuer", web)
        self.assertNotIn("var.monitoring_split_zabbix_web_client_issuer", web)
        self.assertIn("var.monitoring_split_zabbix_server_cert_subject", web)
        self.assertEqual(self.tf.count("must be an ASCII-printable X.509 DN"), 6)

    def test_zabbix_74_official_container_tls_environment_contract(self):
        server = self.tf.split('zabbix-server = {', 1)[1].split('zabbix-web = {', 1)[0]
        web = self.tf.split('zabbix-web = {', 1)[1].split('grafana = {', 1)[0]
        server_env = [
            'ZBX_TLSLISTEN',
            'ZBX_TLSCAFILE',
            'ZBX_TLSCERTFILE',
            'ZBX_TLSKEYFILE',
            'ZBX_TLS_FRONTENDACCEPT',
            'ZBX_TLSFRONTENDCERTISSUER',
            'ZBX_TLSFRONTENDCERTSUBJECT',
            'ZBX_DBTLSCONNECT',
            'ZBX_DBTLSCAFILE',
        ]
        frontend_env = [
            'ZBX_SERVER_TLS_ACTIVE',
            'ZBX_SERVER_TLS_CAFILE',
            'ZBX_SERVER_TLS_KEYFILE',
            'ZBX_SERVER_TLS_CERTFILE',
            'ZBX_SERVER_TLS_CERT_ISSUER',
            'ZBX_SERVER_TLS_CERT_SUBJECT',
            'ZBX_DB_ENCRYPTION',
            'ZBX_DB_VERIFY_HOST',
            'ZBX_DB_CA_FILE',
        ]
        for name in server_env:
            with self.subTest(component="zabbix-server", variable=name):
                self.assertIn('name = "' + name + '"', server)
        for name in frontend_env:
            with self.subTest(component="zabbix-web", variable=name):
                self.assertIn('name = "' + name + '"', web)
        self.assertNotIn("ZBX_TLS_FRONTEND_ACCEPT", server)
        self.assertNotIn("ZBX_SERVER_TLS_CA_FILE", web)

    def test_zabbix_web_https_wrapper_replaces_the_upstream_include(self):
        dockerfile = (ROOT / "monitoring/Dockerfile.readonly").read_text()
        wrapper = (ROOT / "monitoring/nginx/zabbix-web-mtls-server-ssl.conf").read_text()
        self.assertIn(
            "COPY monitoring/nginx/zabbix-web-mtls-server-ssl.conf /etc/nginx/includes/server-ssl.conf",
            dockerfile,
        )
        self.assertIn("ssl_client_certificate /etc/ssl/nginx/client-ca.crt;", wrapper)
        self.assertIn("ssl_verify_client on;", wrapper)
        self.assertIn("ssl_protocols TLSv1.2 TLSv1.3;", wrapper)

    def test_collector_api_clients_are_hostname_verified_and_distinct(self):
        collector = self.tf.split('collector = {', 1)[1]
        self.assertIn("NOVA_SPLIT_MTLS_ENABLED", collector)
        self.assertIn("NOVA_COLLECTOR_ZABBIX_WEB_TLS_HOST", collector)
        self.assertIn("NOVA_COLLECTOR_GRAFANA_PROXY_TLS_HOST", collector)
        self.assertIn("NOVA_ZABBIX_SENDER_ISSUER", collector)
        self.assertIn("NOVA_GRAFANA_ZABBIX_TLS_MODE", collector)
        self.assertNotIn("CERT_NONE", self.tf)

    def test_server_web_and_grafana_use_separate_database_owners_and_verified_tls(self):
        for value in ["nova_split_zabbix", "nova_split_grafana", "verify_full",
                      "ZBX_DBTLSCAFILE", "ZBX_DB_VERIFY_HOST", "GF_DATABASE_CA_CERT_PATH"]:
            self.assertIn(value, self.tf)

    def test_collector_receives_no_server_private_key_secrets(self):
        access = self.identity.split("monitoring_split_secret_access = {", 1)[1].split("\n  }", 1)[0]
        collector = access.split("collector", 1)[1].split("db-init", 1)[0]
        self.assertNotIn("zabbix-server-tls", collector)
        self.assertNotIn("zabbix-web-tls", collector)
        self.assertNotIn("grafana-proxy-server-tls", collector)

    def test_security_group_path_has_only_required_service_edges_and_alb_path(self):
        self.assertIn('source = "collector", target = "grafana", port = 8443', self.network)
        self.assertIn('source = "collector", target = "zabbix-web", port = 8443', self.network)
        self.assertIn('source = "collector", target = "zabbix-server", port = 10051', self.network)
        self.assertNotIn('source = "zabbix-server", target = "grafana", port = 8443', self.network)


    def test_all_split_application_images_require_immutable_digests(self):
        required = [
            'can(regex("^zabbix/zabbix-server-pgsql@sha256:[0-9a-f]{64}$", var.zabbix_server_image))',
            'can(regex("^zabbix/zabbix-web-nginx-pgsql@sha256:[0-9a-f]{64}$", var.zabbix_web_image))',
            'can(regex("^grafana/grafana@sha256:[0-9a-f]{64}$", var.grafana_image))',
        ]
        for expression in required:
            with self.subTest(expression=expression):
                self.assertIn(expression, self.tf)
        # Existing combined-monitoring defaults remain version tags. The split
        # candidate must fail closed until sandbox-specific digest overrides exist.
        dev_tfvars = (ROOT / "config/dev.tfvars").read_text()
        self.assertIn('zabbix_server_image                   = "zabbix/zabbix-server-pgsql:alpine-7.4.15"', dev_tfvars)
        self.assertIn('zabbix_web_image                      = "zabbix/zabbix-web-nginx-pgsql:alpine-7.4.15"', dev_tfvars)
        self.assertIn('grafana_image                         = "grafana/grafana:13.2.3"', dev_tfvars)
