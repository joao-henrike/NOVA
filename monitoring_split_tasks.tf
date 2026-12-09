# Isolated monitoring task-definition candidate. Definitions only: no ECS services,
# RunTask invocation, service discovery registration, or legacy task mutation.
variable "monitoring_split_task_definitions_candidate" {
  description = "Register isolated monitoring Fargate task definitions in a reviewed distinct dev sandbox. Never creates ECS services or launches tasks."
  type        = bool
  default     = false
}

variable "monitoring_split_python_image" {
  description = "Reviewed immutable AWS Lambda Python 3.12 base image digest; this runtime includes boto3 for Collector AWS API access."
  type        = string
  default     = ""

  validation {
    condition     = var.monitoring_split_python_image == "" || can(regex("^public.ecr.aws/lambda/python@sha256:[0-9a-f]{64}$", var.monitoring_split_python_image))
    error_message = "Use an immutable public.ecr.aws/lambda/python sha256 digest."
  }
}

variable "monitoring_split_nginx_image" {
  description = "Reviewed immutable Docker Hub Nginx Alpine image digest used by the Grafana mTLS reverse proxy."
  type        = string
  default     = ""

  validation {
    condition     = var.monitoring_split_nginx_image == "" || can(regex("^docker.io/library/nginx@sha256:[0-9a-f]{64}$", var.monitoring_split_nginx_image))
    error_message = "Use an immutable docker.io/library/nginx sha256 digest."
  }
}

variable "monitoring_split_collector_sender_issuer" {
  description = "Exact X.509 issuer DN expected for the Zabbix trapper Collector sender certificate."
  type        = string
  default     = ""
  validation {
    condition = var.monitoring_split_collector_sender_issuer == "" || (
      length(var.monitoring_split_collector_sender_issuer) <= 1024 &&
      can(regex("^[ -~]+$", var.monitoring_split_collector_sender_issuer))
    )
    error_message = "monitoring_split_collector_sender_issuer must be an ASCII-printable X.509 DN of at most 1024 characters."
  }
}

variable "monitoring_split_collector_sender_subject" {
  description = "Exact X.509 subject DN expected for the Zabbix trapper Collector sender certificate."
  type        = string
  default     = ""
  validation {
    condition = var.monitoring_split_collector_sender_subject == "" || (
      length(var.monitoring_split_collector_sender_subject) <= 1024 &&
      can(regex("^[ -~]+$", var.monitoring_split_collector_sender_subject))
    )
    error_message = "monitoring_split_collector_sender_subject must be an ASCII-printable X.509 DN of at most 1024 characters."
  }
}

variable "monitoring_split_zabbix_web_client_issuer" {
  description = "Exact X.509 issuer DN expected for the Zabbix Web frontend-to-server client certificate."
  type        = string
  default     = ""
  validation {
    condition = var.monitoring_split_zabbix_web_client_issuer == "" || (
      length(var.monitoring_split_zabbix_web_client_issuer) <= 1024 &&
      can(regex("^[ -~]+$", var.monitoring_split_zabbix_web_client_issuer))
    )
    error_message = "monitoring_split_zabbix_web_client_issuer must be an ASCII-printable X.509 DN of at most 1024 characters."
  }
}

variable "monitoring_split_zabbix_web_client_subject" {
  description = "Exact X.509 subject DN expected for the Zabbix Web frontend-to-server client certificate."
  type        = string
  default     = ""
  validation {
    condition = var.monitoring_split_zabbix_web_client_subject == "" || (
      length(var.monitoring_split_zabbix_web_client_subject) <= 1024 &&
      can(regex("^[ -~]+$", var.monitoring_split_zabbix_web_client_subject))
    )
    error_message = "monitoring_split_zabbix_web_client_subject must be an ASCII-printable X.509 DN of at most 1024 characters."
  }
}

variable "monitoring_split_zabbix_server_cert_issuer" {
  description = "Exact X.509 issuer DN of the Zabbix Server certificate validated by the Zabbix Web frontend."
  type        = string
  default     = ""

  validation {
    condition = var.monitoring_split_zabbix_server_cert_issuer == "" || (
      length(var.monitoring_split_zabbix_server_cert_issuer) <= 1024 &&
      can(regex("^[ -~]+$", var.monitoring_split_zabbix_server_cert_issuer))
    )
    error_message = "monitoring_split_zabbix_server_cert_issuer must be an ASCII-printable X.509 DN of at most 1024 characters."
  }
}

variable "monitoring_split_zabbix_server_cert_subject" {
  description = "Exact X.509 subject DN of the Zabbix Server certificate validated by the Zabbix Web frontend."
  type        = string
  default     = ""

  validation {
    condition = var.monitoring_split_zabbix_server_cert_subject == "" || (
      length(var.monitoring_split_zabbix_server_cert_subject) <= 1024 &&
      can(regex("^[ -~]+$", var.monitoring_split_zabbix_server_cert_subject))
    )
    error_message = "monitoring_split_zabbix_server_cert_subject must be an ASCII-printable X.509 DN of at most 1024 characters."
  }
}

locals {
  # Split secrets are absent in the default monolithic deployment. Guard every
  # optional reference; the split task precondition requires the candidate map
  # to be populated before any split task definition can be registered.
  monitoring_split_namespace = "monitoring.${local.name}.internal"

  # Grafana OSS does not offer mTLS on its HTTP server. A private Nginx sidecar
  # terminates mTLS on 8443 and proxies only to Grafana's task-local 3000 port.
  monitoring_split_grafana_proxy_config = <<-NGINX
    server {
      listen 8443 ssl;
      server_name _;
      ssl_certificate /run/nova/tls/grafana-proxy/server.crt;
      ssl_certificate_key /run/nova/tls/grafana-proxy/server.key;
      ssl_client_certificate /run/nova/tls/grafana-proxy/client-ca.crt;
      ssl_verify_client on;
      ssl_verify_depth 2;
      ssl_protocols TLSv1.2 TLSv1.3;

      location /grafana/ {
        proxy_pass http://127.0.0.1:${var.grafana_container_port}/grafana/;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
      }
    }
  NGINX

  monitoring_split_materializer_b64 = base64gzip(file("${path.module}/monitoring/tls_materialize.py"))
  monitoring_split_bootstrap_b64    = base64gzip(file("${path.module}/monitoring/bootstrap.py"))
  monitoring_split_collector_b64    = base64gzip(file("${path.module}/monitoring/collector.py"))

  monitoring_split_task_specs = {
    zabbix-server = {
      cpu     = "512"
      memory  = "1024"
      volumes = ["tmp", "zabbix-etc", "zabbix-runtime", "zabbix-data"]
      containers = [
        {
          name                   = "tls-materializer"
          image                  = var.monitoring_split_python_image
          essential              = false
          cpu                    = 0
          memory                 = 128
          user                   = "0:0"
          readonlyRootFilesystem = true
          entryPoint             = ["/bin/sh", "-ec"]
          command                = ["python3.12 -c \"import base64,gzip,os; open('/tmp/tls_materialize.py','wb').write(gzip.decompress(base64.b64decode(os.environ['NOVA_TLS_MATERIALIZER_B64'])))\" && python3.12 /tmp/tls_materialize.py && chown -R 1997:1995 /var/lib/zabbix /tmp && chmod 0750 /var/lib/zabbix /tmp"]

          environment = [
            { name = "NOVA_TLS_PROFILES", value = "zabbix-server" },
            { name = "NOVA_TLS_MATERIALIZER_B64", value = local.monitoring_split_materializer_b64 },
            { name = "NOVA_TLS_RDS_CA_PEM", value = var.rds_ca_bundle_pem }
          ]
          secrets = [
            { name = "NOVA_TLS_SERVER_CERT_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["zabbix-server-tls"].arn, "")}:server_certificate_pem::" },
            { name = "NOVA_TLS_SERVER_KEY_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["zabbix-server-tls"].arn, "")}:server_private_key_pem::" },
            { name = "NOVA_TLS_CLIENT_CA_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["zabbix-server-tls"].arn, "")}:client_ca_pem::" }
          ]
          mountPoints = [
            { sourceVolume = "zabbix-runtime", containerPath = "/run/zabbix", readOnly = false },
            { sourceVolume = "zabbix-data", containerPath = "/var/lib/zabbix", readOnly = false },
            { sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }
          ]
          logConfiguration = {
            logDriver = "awslogs"
            options = {
              "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
              "awslogs-region"        = var.aws_region
              "awslogs-stream-prefix" = "split-zabbix-server"
            }
          }
        },
        {
          name                   = "zabbix-server"
          image                  = var.zabbix_server_image
          essential              = true
          cpu                    = 512
          memory                 = 896
          user                   = "1997:1995"
          readonlyRootFilesystem = true
          mountPoints = [
            { sourceVolume = "zabbix-etc", containerPath = "/etc/zabbix", readOnly = false },
            { sourceVolume = "zabbix-runtime", containerPath = "/run/zabbix", readOnly = false },
            { sourceVolume = "zabbix-data", containerPath = "/var/lib/zabbix", readOnly = false },
            { sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }
          ]
          portMappings = [{
            name          = "zabbix-server"
            containerPort = 10051
            hostPort      = 10051
            protocol      = "tcp"
          }]
          environment = [
            { name = "DB_SERVER_HOST", value = aws_db_instance.monitoring.address },
            { name = "DB_SERVER_PORT", value = tostring(aws_db_instance.monitoring.port) },
            { name = "POSTGRES_DB", value = "nova_split_zabbix" },
            { name = "POSTGRES_USER", value = "nova_split_zabbix" },
            { name = "ZBX_SERVER_NAME", value = "${local.name}-zabbix" },
            { name = "ZBX_TLSLISTEN", value = "required" },
            { name = "ZBX_TLSCAFILE", value = "/run/zabbix/tls/client-ca.crt" },
            { name = "ZBX_TLSCERTFILE", value = "/run/zabbix/tls/server.crt" },
            { name = "ZBX_TLSKEYFILE", value = "/run/zabbix/tls/server.key" },
            { name = "ZBX_TLS_FRONTENDACCEPT", value = "cert" },
            { name = "ZBX_TLSFRONTENDCERTISSUER", value = var.monitoring_split_zabbix_web_client_issuer },
            { name = "ZBX_TLSFRONTENDCERTSUBJECT", value = var.monitoring_split_zabbix_web_client_subject },
            { name = "ZBX_DBTLSCONNECT", value = "verify_full" },
            { name = "ZBX_DBTLSCAFILE", value = "/run/zabbix/tls/rds-ca.pem" }
          ]
          secrets = [
            { name = "POSTGRES_PASSWORD", valueFrom = try(aws_secretsmanager_secret.monitoring_split["zabbix-db"].arn, "") }
          ]
          dependsOn = [{ containerName = "tls-materializer", condition = "SUCCESS" }]
          logConfiguration = {
            logDriver = "awslogs"
            options = {
              "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
              "awslogs-region"        = var.aws_region
              "awslogs-stream-prefix" = "split-zabbix-server"
            }
          }
        }
      ]
    }

    zabbix-web = {
      cpu     = "512"
      memory  = "1024"
      volumes = ["tls", "tmp", "zabbix-etc", "nginx-etc", "nginx-data", "php-sessions", "runtime"]
      containers = [
        {
          name                   = "tls-materializer"
          image                  = var.monitoring_split_python_image
          essential              = false
          cpu                    = 0
          memory                 = 128
          user                   = "0:0"
          readonlyRootFilesystem = true
          entryPoint             = ["/bin/sh", "-ec"]
          command                = ["python3.12 -c \"import base64,gzip,os; open('/tmp/tls_materialize.py','wb').write(gzip.decompress(base64.b64decode(os.environ['NOVA_TLS_MATERIALIZER_B64'])))\" && python3.12 /tmp/tls_materialize.py && chown -R 1997:1995 /var/lib/nginx /var/lib/php/session /tmp && chmod 0750 /var/lib/nginx /var/lib/php/session /tmp"]
          environment = [
            { name = "NOVA_TLS_PROFILES", value = "zabbix-web" },
            { name = "NOVA_TLS_MATERIALIZER_B64", value = local.monitoring_split_materializer_b64 },
            { name = "NOVA_TLS_RDS_CA_PEM", value = var.rds_ca_bundle_pem }
          ]
          secrets = [
            { name = "NOVA_TLS_SERVER_CERT_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["zabbix-web-tls"].arn, "")}:nginx_certificate_pem::" },
            { name = "NOVA_TLS_SERVER_KEY_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["zabbix-web-tls"].arn, "")}:nginx_private_key_pem::" },
            { name = "NOVA_TLS_DH_PARAMETERS_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["zabbix-web-tls"].arn, "")}:dh_parameters_pem::" },
            { name = "NOVA_TLS_CLIENT_CA_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["zabbix-web-tls"].arn, "")}:web_client_ca_pem::" },
            { name = "NOVA_TLS_ZABBIX_SERVER_CA_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["zabbix-web-tls"].arn, "")}:zabbix_server_ca_pem::" },
            { name = "NOVA_TLS_ZABBIX_WEB_CLIENT_CERT_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["zabbix-web-tls"].arn, "")}:zabbix_web_client_certificate_pem::" },
            { name = "NOVA_TLS_ZABBIX_WEB_CLIENT_KEY_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["zabbix-web-tls"].arn, "")}:zabbix_web_client_private_key_pem::" }
          ]
          mountPoints = [
            { sourceVolume = "tls", containerPath = "/etc/ssl/nginx", readOnly = false },
            { sourceVolume = "nginx-data", containerPath = "/var/lib/nginx", readOnly = false },
            { sourceVolume = "php-sessions", containerPath = "/var/lib/php/session", readOnly = false },
            { sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }
          ]
          logConfiguration = {
            logDriver = "awslogs"
            options = {
              "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
              "awslogs-region"        = var.aws_region
              "awslogs-stream-prefix" = "split-zabbix-web"
            }
          }
        },
        {
          name                   = "zabbix-web"
          image                  = var.zabbix_web_image
          essential              = true
          cpu                    = 512
          memory                 = 896
          user                   = "1997:1995"
          readonlyRootFilesystem = true
          mountPoints = [
            { sourceVolume = "zabbix-etc", containerPath = "/etc/zabbix", readOnly = false },
            { sourceVolume = "nginx-etc", containerPath = "/etc/nginx", readOnly = false },
            { sourceVolume = "tls", containerPath = "/etc/ssl/nginx", readOnly = true },
            { sourceVolume = "nginx-data", containerPath = "/var/lib/nginx", readOnly = false },
            { sourceVolume = "php-sessions", containerPath = "/var/lib/php/session", readOnly = false },
            { sourceVolume = "runtime", containerPath = "/run", readOnly = false },
            { sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }
          ]
          portMappings = [
            { name = "zabbix-web-http", containerPort = 8080, hostPort = 8080, protocol = "tcp" },
            { name = "zabbix-web-https", containerPort = 8443, hostPort = 8443, protocol = "tcp" }
          ]
          environment = [
            { name = "DB_SERVER_HOST", value = aws_db_instance.monitoring.address },
            { name = "DB_SERVER_PORT", value = tostring(aws_db_instance.monitoring.port) },
            { name = "POSTGRES_DB", value = "nova_split_zabbix" },
            { name = "POSTGRES_USER", value = "nova_split_zabbix" },
            { name = "PHP_TZ", value = var.monitoring_timezone },
            { name = "ZBX_SERVER_HOST", value = "zabbix-server.${local.monitoring_split_namespace}" },
            { name = "ZBX_SERVER_PORT", value = "10051" },
            { name = "ZBX_SERVER_TLS_ACTIVE", value = "true" },
            { name = "ZBX_SERVER_TLS_CAFILE", value = "/etc/ssl/nginx/zabbix-server-ca.crt" },
            { name = "ZBX_SERVER_TLS_KEYFILE", value = "/etc/ssl/nginx/zabbix-web-client.key" },
            { name = "ZBX_SERVER_TLS_CERTFILE", value = "/etc/ssl/nginx/zabbix-web-client.crt" },
            { name = "ZBX_SERVER_TLS_CERT_ISSUER", value = var.monitoring_split_zabbix_server_cert_issuer },
            { name = "ZBX_SERVER_TLS_CERT_SUBJECT", value = var.monitoring_split_zabbix_server_cert_subject },
            { name = "ZBX_DB_ENCRYPTION", value = "true" },
            { name = "ZBX_DB_VERIFY_HOST", value = "true" },
            { name = "ZBX_DB_CA_FILE", value = "/etc/ssl/nginx/rds-ca.pem" }
          ]
          secrets = [
            { name = "POSTGRES_PASSWORD", valueFrom = try(aws_secretsmanager_secret.monitoring_split["zabbix-db"].arn, "") }
          ]
          dependsOn = [{ containerName = "tls-materializer", condition = "SUCCESS" }]
          healthCheck = {
            command     = ["CMD-SHELL", "wget -q -O - http://127.0.0.1:8080/ >/dev/null || exit 1"]
            interval    = 30
            timeout     = 5
            retries     = 5
            startPeriod = 60
          }
          logConfiguration = {
            logDriver = "awslogs"
            options = {
              "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
              "awslogs-region"        = var.aws_region
              "awslogs-stream-prefix" = "split-zabbix-web"
            }
          }
        }
      ]
    }

    grafana = {
      cpu     = "512"
      memory  = "2048"
      volumes = ["grafana-zabbix-tls", "grafana-proxy-tls", "grafana-data", "tmp", "proxy-conf", "proxy-cache", "proxy-run"]
      containers = [
        {
          name                   = "tls-materializer"
          image                  = var.monitoring_split_python_image
          essential              = false
          cpu                    = 0
          memory                 = 128
          user                   = "0:0"
          readonlyRootFilesystem = true
          entryPoint             = ["/bin/sh", "-ec"]
          command                = ["python3.12 -c \"import base64,gzip,os; open('/tmp/tls_materialize.py','wb').write(gzip.decompress(base64.b64decode(os.environ['NOVA_TLS_MATERIALIZER_B64'])))\" && python3.12 /tmp/tls_materialize.py && chown -R 472:0 /var/lib/grafana /tmp && chmod 0750 /var/lib/grafana /tmp"]
          environment = [
            { name = "NOVA_TLS_PROFILES", value = "grafana-zabbix-client,grafana-proxy-server" },
            { name = "NOVA_TLS_MATERIALIZER_B64", value = local.monitoring_split_materializer_b64 },
            { name = "NOVA_TLS_RDS_CA_PEM", value = var.rds_ca_bundle_pem }
          ]
          secrets = [
            { name = "NOVA_TLS_CA_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["grafana-zabbix-client-tls"].arn, "")}:ca_pem::" },
            { name = "NOVA_TLS_CLIENT_CERT_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["grafana-zabbix-client-tls"].arn, "")}:client_certificate_pem::" },
            { name = "NOVA_TLS_CLIENT_KEY_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["grafana-zabbix-client-tls"].arn, "")}:client_private_key_pem::" },
            { name = "NOVA_TLS_SERVER_CERT_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["grafana-proxy-server-tls"].arn, "")}:server_certificate_pem::" },
            { name = "NOVA_TLS_SERVER_KEY_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["grafana-proxy-server-tls"].arn, "")}:server_private_key_pem::" },
            { name = "NOVA_TLS_CLIENT_CA_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["grafana-proxy-server-tls"].arn, "")}:client_ca_pem::" }
          ]
          mountPoints = [
            { sourceVolume = "grafana-zabbix-tls", containerPath = "/run/nova/tls/grafana-zabbix", readOnly = false },
            { sourceVolume = "grafana-proxy-tls", containerPath = "/run/nova/tls/grafana-proxy", readOnly = false },
            { sourceVolume = "grafana-data", containerPath = "/var/lib/grafana", readOnly = false },
            { sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }
          ]
          logConfiguration = {
            logDriver = "awslogs"
            options = {
              "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
              "awslogs-region"        = var.aws_region
              "awslogs-stream-prefix" = "split-grafana"
            }
          }
        },
        {
          name                   = "grafana"
          image                  = var.grafana_image
          essential              = true
          cpu                    = 384
          memory                 = 1408
          user                   = "472:0"
          readonlyRootFilesystem = true
          mountPoints = [
            { sourceVolume = "grafana-zabbix-tls", containerPath = "/run/nova/tls/grafana-zabbix", readOnly = true },
            { sourceVolume = "grafana-data", containerPath = "/var/lib/grafana", readOnly = false },
            { sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }
          ]
          portMappings = [{
            name          = "grafana"
            containerPort = var.grafana_container_port
            hostPort      = var.grafana_container_port
            protocol      = "tcp"
          }]
          environment = [
            { name = "GF_LOG_MODE", value = "console" },
            { name = "GF_SERVER_PROTOCOL", value = "http" },
            { name = "GF_SERVER_HTTP_PORT", value = tostring(var.grafana_container_port) },
            { name = "GF_SERVER_ROOT_URL", value = var.enable_public_alb ? (var.acm_certificate_arn != "" && var.alb_domain_name != "" ? "https://${var.alb_domain_name}/grafana/" : "http://${aws_lb.this[0].dns_name}/grafana/") : "https://grafana.${local.monitoring_split_namespace}:8443/grafana/" },
            { name = "GF_SERVER_SERVE_FROM_SUB_PATH", value = "true" },
            { name = "GF_SECURITY_COOKIE_SECURE", value = tostring(!var.enable_public_alb || (var.acm_certificate_arn != "" && var.alb_domain_name != "")) },
            { name = "GF_DATABASE_TYPE", value = "postgres" },
            { name = "GF_DATABASE_HOST", value = "${aws_db_instance.monitoring.address}:${aws_db_instance.monitoring.port}" },
            { name = "GF_DATABASE_NAME", value = "nova_split_grafana" },
            { name = "GF_DATABASE_USER", value = "nova_split_grafana" },
            { name = "GF_DATABASE_SSL_MODE", value = "verify-full" },
            { name = "GF_DATABASE_CA_CERT_PATH", value = "/run/nova/tls/grafana-zabbix/rds-ca.pem" },
            { name = "GF_DATABASE_MAX_OPEN_CONN", value = "15" },
            { name = "GF_DATABASE_MAX_IDLE_CONN", value = "5" },
            { name = "GF_PLUGINS_PREINSTALL", value = var.grafana_zabbix_plugin },
            { name = "GF_USERS_ALLOW_SIGN_UP", value = "false" }
          ]
          secrets = [
            { name = "GF_SECURITY_ADMIN_PASSWORD", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["grafana-admin"].arn, "")}:password::" },
            { name = "GF_DATABASE_PASSWORD", valueFrom = try(aws_secretsmanager_secret.monitoring_split["grafana-db"].arn, "") },
            { name = "GF_SECURITY_SECRET_KEY", valueFrom = try(aws_secretsmanager_secret.monitoring_split["grafana-encryption"].arn, "") }
          ]
          dependsOn = [{ containerName = "tls-materializer", condition = "SUCCESS" }]
          healthCheck = {
            command     = ["CMD-SHELL", "wget -q -O - http://127.0.0.1:${var.grafana_container_port}/grafana/api/health >/dev/null || exit 1"]
            interval    = 30
            timeout     = 5
            retries     = 5
            startPeriod = 90
          }
          logConfiguration = {
            logDriver = "awslogs"
            options = {
              "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
              "awslogs-region"        = var.aws_region
              "awslogs-stream-prefix" = "split-grafana"
            }
          }
        },
        {
          name                   = "grafana-mtls-proxy"
          image                  = var.monitoring_split_nginx_image
          essential              = true
          cpu                    = 128
          memory                 = 384
          readonlyRootFilesystem = true
          entryPoint             = ["/bin/sh", "-ec"]
          command = [
            "printf '%s' \"$NOVA_GRAFANA_PROXY_CONFIG_B64\" | base64 -d > /etc/nginx/conf.d/default.conf && mkdir -p /var/cache/nginx/client_temp /var/cache/nginx/proxy_temp /var/run && chown -R nginx:nginx /var/cache/nginx && chmod 0750 /var/cache/nginx && exec nginx -g 'daemon off;'"
          ]
          environment = [
            { name = "NOVA_GRAFANA_PROXY_CONFIG_B64", value = base64encode(local.monitoring_split_grafana_proxy_config) }
          ]
          mountPoints = [
            { sourceVolume = "proxy-conf", containerPath = "/etc/nginx/conf.d", readOnly = false },
            { sourceVolume = "grafana-proxy-tls", containerPath = "/run/nova/tls/grafana-proxy", readOnly = true },
            { sourceVolume = "proxy-cache", containerPath = "/var/cache/nginx", readOnly = false },
            { sourceVolume = "proxy-run", containerPath = "/var/run", readOnly = false }
          ]
          portMappings = [{
            name          = "grafana-mtls"
            containerPort = 8443
            hostPort      = 8443
            protocol      = "tcp"
          }]
          dependsOn = [
            { containerName = "tls-materializer", condition = "SUCCESS" },
            { containerName = "grafana", condition = "HEALTHY" }
          ]
          logConfiguration = {
            logDriver = "awslogs"
            options = {
              "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
              "awslogs-region"        = var.aws_region
              "awslogs-stream-prefix" = "split-grafana"
            }
          }
        }
      ]
    }

    collector = {
      cpu     = "512"
      memory  = "2048"
      volumes = ["sender-tls", "grafana-client-tls", "zabbix-web-client-tls", "grafana-datasource-tls", "tmp"]
      containers = [
        {
          name                   = "tls-materializer"
          image                  = var.monitoring_split_python_image
          essential              = false
          cpu                    = 0
          memory                 = 128
          user                   = "0:0"
          readonlyRootFilesystem = true
          entryPoint             = ["/bin/sh", "-ec"]
          command                = ["python3.12 -c \"import base64,gzip,os; open('/tmp/tls_materialize.py','wb').write(gzip.decompress(base64.b64decode(os.environ['NOVA_TLS_MATERIALIZER_B64'])))\" && python3.12 /tmp/tls_materialize.py && chown -R 10001:10001 /tmp && chmod 0700 /tmp"]
          environment = [
            { name = "NOVA_TLS_PROFILES", value = "collector-sender,collector-grafana-proxy-client,collector-zabbix-web-client,collector-grafana-datasource-client" },
            { name = "NOVA_TLS_MATERIALIZER_B64", value = local.monitoring_split_materializer_b64 }
          ]
          secrets = [
            { name = "NOVA_TLS_CA_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["collector-sender-tls"].arn, "")}:ca_pem::" },
            { name = "NOVA_TLS_CLIENT_CERT_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["collector-sender-tls"].arn, "")}:client_certificate_pem::" },
            { name = "NOVA_TLS_CLIENT_KEY_PEM", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["collector-sender-tls"].arn, "")}:client_private_key_pem::" },
            { name = "NOVA_TLS_CA_PEM_GRAFANA_PROXY", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["collector-grafana-proxy-client-tls"].arn, "")}:ca_pem::" },
            { name = "NOVA_TLS_CLIENT_CERT_PEM_GRAFANA_PROXY", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["collector-grafana-proxy-client-tls"].arn, "")}:client_certificate_pem::" },
            { name = "NOVA_TLS_CLIENT_KEY_PEM_GRAFANA_PROXY", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["collector-grafana-proxy-client-tls"].arn, "")}:client_private_key_pem::" },
            { name = "NOVA_TLS_CA_PEM_ZABBIX_WEB", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["collector-zabbix-web-client-tls"].arn, "")}:ca_pem::" },
            { name = "NOVA_TLS_CLIENT_CERT_PEM_ZABBIX_WEB", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["collector-zabbix-web-client-tls"].arn, "")}:client_certificate_pem::" },
            { name = "NOVA_TLS_CLIENT_KEY_PEM_ZABBIX_WEB", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["collector-zabbix-web-client-tls"].arn, "")}:client_private_key_pem::" },
            { name = "NOVA_TLS_CA_PEM_GRAFANA_DATASOURCE", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["grafana-zabbix-client-tls"].arn, "")}:ca_pem::" },
            { name = "NOVA_TLS_CLIENT_CERT_PEM_GRAFANA_DATASOURCE", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["grafana-zabbix-client-tls"].arn, "")}:client_certificate_pem::" },
            { name = "NOVA_TLS_CLIENT_KEY_PEM_GRAFANA_DATASOURCE", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["grafana-zabbix-client-tls"].arn, "")}:client_private_key_pem::" }
          ]
          mountPoints = [
            { sourceVolume = "sender-tls", containerPath = "/run/nova/tls/collector", readOnly = false },
            { sourceVolume = "grafana-client-tls", containerPath = "/run/nova/tls/grafana-client", readOnly = false },
            { sourceVolume = "zabbix-web-client-tls", containerPath = "/run/nova/tls/zabbix-web-client", readOnly = false },
            { sourceVolume = "grafana-datasource-tls", containerPath = "/run/nova/tls/grafana-datasource-client", readOnly = false },
            { sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }
          ]
          logConfiguration = {
            logDriver = "awslogs"
            options = {
              "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
              "awslogs-region"        = var.aws_region
              "awslogs-stream-prefix" = "split-collector"
            }
          }
        },
        {
          name                   = "collector"
          image                  = var.monitoring_split_python_image
          essential              = true
          cpu                    = 512
          memory                 = 1920
          user                   = "10001:10001"
          readonlyRootFilesystem = true
          entryPoint             = ["/bin/sh", "-ec"]
          command = [
            "python3.12 -c \"import base64,gzip,os; open('/tmp/bootstrap.py','wb').write(gzip.decompress(base64.b64decode(os.environ['MONITOR_BOOTSTRAP_SCRIPT_B64'])))\" && (until python3.12 /tmp/bootstrap.py; do sleep 30; done) && rm -f /tmp/nova-monitoring-ready && python3.12 -c \"import base64,gzip,os; open('/tmp/nova_collector.py','wb').write(gzip.decompress(base64.b64decode(os.environ['NOVA_COLLECTOR_SCRIPT_B64'])))\" && exec python3.12 -u /tmp/nova_collector.py"
          ]
          mountPoints = [
            { sourceVolume = "sender-tls", containerPath = "/run/nova/tls/collector", readOnly = true },
            { sourceVolume = "grafana-client-tls", containerPath = "/run/nova/tls/grafana-client", readOnly = true },
            { sourceVolume = "zabbix-web-client-tls", containerPath = "/run/nova/tls/zabbix-web-client", readOnly = true },
            { sourceVolume = "grafana-datasource-tls", containerPath = "/run/nova/tls/grafana-datasource-client", readOnly = true },
            { sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }
          ]
          environment = [
            { name = "PYTHONDONTWRITEBYTECODE", value = "1" },
            { name = "MONITOR_BOOTSTRAP_SCRIPT_B64", value = local.monitoring_split_bootstrap_b64 },
            { name = "NOVA_COLLECTOR_SCRIPT_B64", value = local.monitoring_split_collector_b64 },
            { name = "NOVA_ZABBIX_CATALOG_B64", value = base64gzip(jsonencode(local.nova_zabbix_catalog)) },
            { name = "NOVA_RESOURCE_VARS", value = jsonencode(local.nova_zabbix_resource_vars) },
            { name = "NOVA_DASHBOARD_BUCKET", value = aws_s3_bucket.monitoring_assets.id },
            { name = "NOVA_DASHBOARD_SHA256", value = aws_s3_object.monitoring_dashboards.source_hash },
            { name = "NOVA_COLLECTION_SECONDS", value = tostring(local.monitoring_collection_seconds) },
            { name = "GRAFANA_URL", value = "https://grafana.${local.monitoring_split_namespace}:8443/grafana" },
            { name = "ZABBIX_URL", value = "https://zabbix-web.${local.monitoring_split_namespace}:8443/api_jsonrpc.php" },
            { name = "GRAFANA_ZABBIX_URL", value = "https://zabbix-web.${local.monitoring_split_namespace}:8443/api_jsonrpc.php" },
            { name = "ZABBIX_WEB_CHECK_URL", value = "http://zabbix-web.${local.monitoring_split_namespace}:8080/" },
            { name = "GRAFANA_HEALTH_CHECK_URL", value = "http://grafana.${local.monitoring_split_namespace}:${var.grafana_container_port}/grafana/api/health" },
            { name = "MONITOR_CLOUDWATCH", value = "true" },
            { name = "AWS_REGION", value = var.aws_region },
            { name = "NOVA_CLUSTER", value = aws_ecs_cluster.this.name },
            { name = "NOVA_APPLICATION_DB", value = aws_db_instance.this.identifier },
            { name = "NOVA_MONITORING_DB", value = aws_db_instance.monitoring.identifier },
            { name = "ZABBIX_PASSWORD_MODE", value = "steady" },
            { name = "NOVA_SPLIT_MTLS_ENABLED", value = "true" },
            { name = "NOVA_ZABBIX_SENDER_HOST", value = "zabbix-server.${local.monitoring_split_namespace}" },
            { name = "NOVA_ZABBIX_TRAPPER_HOST", value = "collector.${local.monitoring_split_namespace}" },
            { name = "NOVA_ZABBIX_SENDER_CA", value = "/run/nova/tls/collector/ca.pem" },
            { name = "NOVA_ZABBIX_SENDER_CERT", value = "/run/nova/tls/collector/client.crt" },
            { name = "NOVA_ZABBIX_SENDER_KEY", value = "/run/nova/tls/collector/client.key" },
            { name = "NOVA_ZABBIX_SENDER_ISSUER", value = var.monitoring_split_collector_sender_issuer },
            { name = "NOVA_ZABBIX_SENDER_SUBJECT", value = var.monitoring_split_collector_sender_subject },
            { name = "NOVA_COLLECTOR_ZABBIX_WEB_TLS_HOST", value = "zabbix-web.${local.monitoring_split_namespace}" },
            { name = "NOVA_COLLECTOR_ZABBIX_WEB_TLS_CA_FILE", value = "/run/nova/tls/zabbix-web-client/ca.pem" },
            { name = "NOVA_COLLECTOR_ZABBIX_WEB_TLS_CERT_FILE", value = "/run/nova/tls/zabbix-web-client/client.crt" },
            { name = "NOVA_COLLECTOR_ZABBIX_WEB_TLS_KEY_FILE", value = "/run/nova/tls/zabbix-web-client/client.key" },
            { name = "NOVA_COLLECTOR_GRAFANA_PROXY_TLS_HOST", value = "grafana.${local.monitoring_split_namespace}" },
            { name = "NOVA_COLLECTOR_GRAFANA_PROXY_TLS_CA_FILE", value = "/run/nova/tls/grafana-client/ca.pem" },
            { name = "NOVA_COLLECTOR_GRAFANA_PROXY_TLS_CERT_FILE", value = "/run/nova/tls/grafana-client/client.crt" },
            { name = "NOVA_COLLECTOR_GRAFANA_PROXY_TLS_KEY_FILE", value = "/run/nova/tls/grafana-client/client.key" },
            { name = "NOVA_GRAFANA_ZABBIX_TLS_MODE", value = "mtls" },
            { name = "NOVA_GRAFANA_ZABBIX_CA_FILE", value = "/run/nova/tls/grafana-datasource-client/ca.pem" },
            { name = "NOVA_GRAFANA_ZABBIX_CLIENT_CERT_FILE", value = "/run/nova/tls/grafana-datasource-client/client.crt" },
            { name = "NOVA_GRAFANA_ZABBIX_CLIENT_KEY_FILE", value = "/run/nova/tls/grafana-datasource-client/client.key" }
          ]
          secrets = [
            { name = "GRAFANA_PASSWORD", valueFrom = "${try(aws_secretsmanager_secret.monitoring_split["grafana-admin"].arn, "")}:password::" },
            { name = "ZABBIX_PASSWORD", valueFrom = try(aws_secretsmanager_secret.monitoring_split["zabbix-api"].arn, "") }
          ]
          dependsOn = [{ containerName = "tls-materializer", condition = "SUCCESS" }]
          restartPolicy = {
            enabled              = true
            restartAttemptPeriod = 60
          }
          healthCheck = {
            command     = ["CMD-SHELL", "test -f /tmp/nova-monitoring-ready && test $(( $(date +%s) - $(cat /tmp/nova-monitoring-ready) )) -lt ${local.monitoring_collection_seconds * 2}"]
            interval    = 30
            timeout     = 5
            retries     = 3
            startPeriod = 300
          }
          logConfiguration = {
            logDriver = "awslogs"
            options = {
              "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
              "awslogs-region"        = var.aws_region
              "awslogs-stream-prefix" = "split-collector"
            }
          }
        }
      ]
    }
  }
}

resource "aws_ecs_task_definition" "monitoring_split" {
  for_each = var.monitoring_split_task_definitions_candidate ? toset(["zabbix-server", "zabbix-web", "grafana", "collector"]) : toset([])

  family                   = "${local.name}-monitoring-split-${each.key}"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = local.monitoring_split_task_specs[each.key].cpu
  memory                   = local.monitoring_split_task_specs[each.key].memory
  execution_role_arn       = aws_iam_role.monitoring_split_execution[each.key].arn
  task_role_arn            = aws_iam_role.monitoring_split_task[each.key].arn

  dynamic "volume" {
    for_each = toset(local.monitoring_split_task_specs[each.key].volumes)
    content {
      name = volume.value
    }
  }

  container_definitions = jsonencode(local.monitoring_split_task_specs[each.key].containers)

  lifecycle {
    precondition {
      condition = (
        var.monitoring_split_identity_candidate &&
        var.monitoring_split_network_candidate &&
        var.monitoring_private_discovery_candidate &&
        var.monitoring_split_db_init_candidate &&
        var.monitoring_db_init_verify_rds_tls &&
        var.monitoring_readonly_candidate &&
        var.monitoring_readonly_repositories &&
        var.environment == "dev" &&
        var.aws_region == "us-east-1" &&
        can(regex("^[0-9]{12}$", var.monitoring_protected_account_id)) &&
        var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id &&
        can(regex("^public.ecr.aws/lambda/python@sha256:[0-9a-f]{64}$", var.monitoring_split_python_image)) &&
        can(regex("^docker.io/library/nginx@sha256:[0-9a-f]{64}$", var.monitoring_split_nginx_image)) &&
        can(regex("^zabbix/zabbix-server-pgsql@sha256:[0-9a-f]{64}$", var.zabbix_server_image)) &&
        can(regex("^zabbix/zabbix-web-nginx-pgsql@sha256:[0-9a-f]{64}$", var.zabbix_web_image)) &&
        can(regex("^grafana/grafana@sha256:[0-9a-f]{64}$", var.grafana_image)) &&
        length(var.rds_ca_bundle_pem) > 0 &&
        sha256(var.rds_ca_bundle_pem) == var.rds_ca_bundle_sha256 &&
        length(var.monitoring_split_collector_sender_issuer) > 0 &&
        length(var.monitoring_split_collector_sender_subject) > 0 &&
        length(var.monitoring_split_zabbix_web_client_issuer) > 0 &&
        length(var.monitoring_split_zabbix_web_client_subject) > 0 &&
        length(var.monitoring_split_zabbix_server_cert_issuer) > 0 &&
        length(var.monitoring_split_zabbix_server_cert_subject) > 0
      )
      error_message = "Split task definitions require isolated identities, private network/discovery, seeded DB initializer prerequisites, immutable utility and Zabbix/Grafana image digests, reviewed RDS CA and exact client certificate DNs."
    }

    precondition {
      condition     = length(jsonencode(local.monitoring_split_task_specs[each.key].containers)) <= 60000
      error_message = "Split monitoring container definitions exceed the conservative 60,000-character ECS payload budget for this task family."
    }
  }

  depends_on = [
    aws_iam_role_policy.monitoring_split_execution,
    aws_iam_role_policy.monitoring_split_collector,
    aws_iam_role_policy.monitoring_split_grafana,
    aws_ecs_task_definition.monitoring_split_db_init
  ]

  tags = merge(local.global_tags, {
    Name      = "${local.name}-monitoring-split-${each.key}"
    Component = "monitoring-split-${each.key}"
  })
}

output "monitoring_split_task_definition_arns" {
  description = "Registered split monitoring task definitions only; no ECS service or task launch is created."
  value       = { for name, task in aws_ecs_task_definition.monitoring_split : name => task.arn }
}
