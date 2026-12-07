SHELL := /usr/bin/env bash
ROOT_DIR := $(shell pwd)
TOOLS_BIN := $(ROOT_DIR)/.tools/bin
VENV_BIN := $(ROOT_DIR)/.venv/bin
TERRAFORM := $(TOOLS_BIN)/terraform
PYTHON := $(VENV_BIN)/python
AWS_REGION ?= us-east-1

.DEFAULT_GOAL := start

.PHONY: start setup doctor validate fmt tflint deploy destroy-all destroy-all-with-secrets inventory-cloud audit-cloud ops ops-help ops-overview ops-services ops-costs ops-inventory ops-logs ops-test ops-shutdown ops-resume up down logs restart test migrate smoke tf-init tf-validate tf-plan test-deployment-contracts

# Default entry point after cloning the repository.
# It prepares the local environment, validates it, and starts the application.
start: setup doctor validate up

setup:
	bash scripts/bootstrap-local.sh

doctor:
	bash scripts/doctor.sh

validate: fmt
	$(PYTHON) -m compileall -q apps/backend/app apps/backend/tests

fmt:
	$(TERRAFORM) fmt -check -recursive

tflint:
	$(TOOLS_BIN)/tflint --init --config .tflint.hcl
	$(TOOLS_BIN)/tflint --config .tflint.hcl --format compact
	$(TOOLS_BIN)/tflint --config .tflint.hcl --format compact --chdir bootstrap

tf-validate:
	bash scripts/terraform-validate.sh

tf-init:
	@test -n "$$TF_STATE_BUCKET" || (echo "Set TF_STATE_BUCKET first"; exit 1)
	$(TERRAFORM) init --backend-config="bucket=$$TF_STATE_BUCKET" --backend-config="region=$(AWS_REGION)" --reconfigure --input=false

tf-plan:
	$(TERRAFORM) plan -refresh=true -lock=true -input=false -no-color

deploy: setup doctor validate
	bash scripts/deploy.sh

# Destructive local pipeline: confirms AWS account/region, tears down all configured
# Terraform states, stops local Compose stacks, then reports AWS resources still present.
destroy-all:
	bash scripts/destroy-all.sh

# Destructive; exact confirmation and 7-day Secrets Manager recovery window.
destroy-all-with-secrets:
	bash scripts/destroy-all.sh --delete-project-secrets

test-deployment-contracts:
	bash scripts/test-deployment-contracts.sh

# Non-destructive AWS inventory of this project's tagged/named resources.
inventory-cloud:
	bash scripts/destroy-all.sh --inventory-only

# Read-only AWS/S3 audit. Detects legacy Terraform ownership before any writes.
audit-cloud:
	@set -e; set -a; source "$${NOVA_CONFIG_ENV:-config/dev.env}"; set +a; python3 scripts/check-cloud-state-ownership.py

# Live AWS operations: read-only by default; state changes require explicit ACTION values.
ACTION ?= menu
ARGS ?=

ops:
	bash scripts/nova-ops.sh "$(ACTION)" $(ARGS)

ops-help:
	bash scripts/nova-ops.sh help

ops-overview:
	bash scripts/nova-ops.sh overview

ops-services:
	bash scripts/nova-ops.sh services

ops-costs:
	bash scripts/nova-ops.sh costs

ops-inventory:
	bash scripts/nova-ops.sh inventory

ops-logs:
	bash scripts/nova-ops.sh logs $(ARGS)

ops-test:
	bash scripts/test-nova-ops.sh

# Full AWS resource shutdown/resume is Terraform-controlled and confirmation-gated.
ops-shutdown:
	bash scripts/nova-ops-infrastructure.sh shutdown

ops-resume:
	bash scripts/nova-ops-infrastructure.sh resume

up:
	docker compose up -d --build

down:
	docker compose down

restart:
	docker compose down
	docker compose up -d --build

logs:
	docker compose logs -f --tail=200

migrate:
	docker compose up -d postgres
	bash scripts/wait-for-postgres.sh
	cd apps/backend && \
		DATABASE_URL=postgresql+psycopg://cloudstart_admin:local-development-only@127.0.0.1:5432/cloudstart \
		DB_HOST=127.0.0.1 DB_PORT=5432 DB_NAME=cloudstart DB_USER=cloudstart_admin DB_PASSWORD=local-development-only \
		$(PYTHON) -m alembic upgrade head

test:
	docker compose up -d postgres
	bash scripts/wait-for-postgres.sh
	cd apps/backend && \
		DATABASE_URL=postgresql+psycopg://cloudstart_admin:local-development-only@127.0.0.1:5432/cloudstart \
		DB_HOST=127.0.0.1 DB_PORT=5432 DB_NAME=cloudstart DB_USER=cloudstart_admin DB_PASSWORD=local-development-only \
		AUTH_JWT_SECRET_KEY=local-test-signing-secret-with-more-than-32-characters \
		AUTH_COOKIE_SECURE=false \
		$(PYTHON) -m alembic upgrade head && \
		$(PYTHON) -m pytest -q

smoke:
	curl --fail --silent --show-error http://127.0.0.1:8080/ >/dev/null
	curl --fail --silent --show-error http://127.0.0.1:8080/health >/dev/null
	curl --fail --silent --show-error http://127.0.0.1:8080/api/health >/dev/null
	curl --fail --silent --show-error http://127.0.0.1:8080/api/info >/dev/null
	curl --fail --silent --show-error http://127.0.0.1:8080/api/health/db >/dev/null
	@status=$(curl --silent --output /tmp/nova-items.json --write-out "%{http_code}" http://127.0.0.1:8080/api/items); \
	test "$$status" = "401"
	@echo "Local smoke tests passed."

# Generate local, account-bound metadata; no AWS provisioning.
.PHONY: account-config
account-config:
	bash scripts/configure-account.sh "$(ACCOUNT)"

.PHONY: infra-audit
infra-audit:
	bash scripts/infra-acceptance-readonly.sh

# Read-only versioned state recovery inventory; backup path must not exist.
.PHONY: state-recovery-review
state-recovery-review:
	python3 scripts/nova_state_recovery.py --account "$(ACCOUNT)" --backup-dir "$(BACKUP_DIR)"

.PHONY: ops-shutdown-preview ops-resume-preview
ops-shutdown-preview:
	bash scripts/nova-ops-infrastructure.sh shutdown --preview

ops-resume-preview:
	bash scripts/nova-ops-infrastructure.sh resume --preview

# Read-only sandbox acceptance. Never deploys or tears down resources.
.PHONY: sandbox-acceptance-test
sandbox-acceptance-test:
	python3 -m unittest discover -s finops/tests -p test_sandbox_acceptance.py -v

# Read-only metadata audit; does not retrieve or rotate secret values.
.PHONY: secret-rotation-review
secret-rotation-review:
	python3 scripts/secret_rotation_review.py --account "$(ACCOUNT)"

.PHONY: production-review-test
production-review-test:
	python3 -m unittest discover -s finops/tests -p test_production_review.py -v

.PHONY: state-recovery-local-test
state-recovery-local-test:
	python3 -m unittest discover -s finops/tests -p test_state_recovery_local.py -v

.PHONY: rds-restore-executor-test
rds-restore-executor-test:
	python3 -m unittest discover -s finops/tests -p test_rds_restore_executor.py -v

.PHONY: ops-lifecycle-test
ops-lifecycle-test:
	python3 -m unittest discover -s finops/tests -p test_ops_lifecycle.py -v

.PHONY: rotation-readiness
rotation-readiness:
	python3 scripts/rotation_readiness.py --account "$(ACCOUNT)"

.PHONY: dr-review
dr-review:
	python3 scripts/disaster_recovery_review.py --account "$(ACCOUNT)" --rpo-minutes "$(RPO_MINUTES)" --min-retention-days "$(RETENTION_DAYS)"

.PHONY: release-review
release-review:
	python3 scripts/release_review.py --account "$(ACCOUNT)" --commit "$(COMMIT)" --inputs "$(INPUTS)" --directory "$(EVIDENCE_DIR)"

.PHONY: monitoring-images-preview
monitoring-images-preview:
	python3 scripts/publish_monitoring_images.py --account "$(ACCOUNT)" --protected-account "$(PROTECTED_ACCOUNT)" --commit "$(COMMIT)"

.PHONY: state-recovery-native-test
state-recovery-native-test:
	python3 -m unittest discover -s finops/tests -p test_state_recovery_native.py -v

.PHONY: restore-sql-probe-test
restore-sql-probe-test:
	python3 -m unittest discover -s finops/tests -p test_rds_restore_sql_probe.py -v

.PHONY: restore-cleanup-test
restore-cleanup-test:
	python3 -m unittest discover -s finops/tests -p test_rds_restore_cleanup.py -v

.PHONY: sandbox-rebuild-test
sandbox-rebuild-test:
	python3 -m unittest discover -s finops/tests -p test_sandbox_rebuild_gate.py -v

.PHONY: sns-review-test
sns-review-test:
	python3 -m unittest discover -s finops/tests -p test_sns_delivery_review.py -v
