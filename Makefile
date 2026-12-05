# DirectUPI monorepo commands (CLAUDE.md §8). CI runs exactly these targets, so they must work locally.
# Requires: GNU make, bash, uv (https://docs.astral.sh/uv/), Python 3.12, Docker (for up/e2e/integration tests).
# On Windows, run from WSL.

SHELL := /usr/bin/env bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-print-directory

UV        ?= uv
COMPOSE   ?= docker compose
SERVICES  := $(notdir $(wildcard services/*))
# Services count as scaffolded once they have a pyproject.toml (generated from templates/py-service in M0.6).
SCAFFOLDED := $(notdir $(patsubst %/pyproject.toml,%,$(wildcard services/*/pyproject.toml)))
PY_LIBS    := $(notdir $(patsubst %/pyproject.toml,%,$(wildcard libs/*/pyproject.toml)))
PY_TOOLS   := $(notdir $(patsubst %/pyproject.toml,%,$(wildcard tools/*/pyproject.toml)))
CONTRACTS_BASE ?= origin/main
REPORTS    := reports
# Registry rulesets need network; set SEMGREP_REGISTRY= to run only the project rules offline.
SEMGREP_REGISTRY ?= --config p/python --config p/secrets
PY_PROJECTS := $(patsubst %/pyproject.toml,%,$(wildcard libs/*/pyproject.toml tools/*/pyproject.toml services/*/pyproject.toml))

# `SERVICE=order` and `SERVICE=order-service` both work; `edge-gateway` has no -service suffix.
SERVICE_DIR = $(firstword $(wildcard services/$(SERVICE)-service services/$(SERVICE)))

# Coverage floors from CLAUDE.md §6.
CRITICAL := order-service matching-service verification-service ledger-service identity-service
COV_MIN   = $(if $(filter $(notdir $(SERVICE_DIR)),$(CRITICAL)),90,80)

.PHONY: help
help: ## List targets
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-16s\033[0m %s\n",$$1,$$2}'

.PHONY: bootstrap
bootstrap: ## Install the dev toolchain and git hooks
	@command -v $(UV) >/dev/null || { echo "uv not found: install it first (see docs/12 §4)"; exit 1; }
	$(UV) sync --group dev
	$(UV) run pre-commit install --install-hooks

.PHONY: lint
lint: ## Run all pre-commit hooks on every file
	$(UV) run pre-commit run --all-files

.PHONY: _require-service
_require-service:
	@[ -n "$(SERVICE)" ] || { echo "Usage: make $(MAKECMDGOALS) SERVICE=<name>  (one of: $(SERVICES))"; exit 2; }
	@[ -n "$(SERVICE_DIR)" ] || { echo "Unknown service '$(SERVICE)'. Known: $(SERVICES)"; exit 2; }
	@[ -f "$(SERVICE_DIR)/pyproject.toml" ] || { echo "$(SERVICE_DIR) is not scaffolded yet (templates/py-service, task M0.6)"; exit 2; }

.PHONY: check
check: _require-service ## Format, lint, types, tests (with coverage floor), security scans for one SERVICE
	cd $(SERVICE_DIR) && $(UV) sync --frozen
	cd $(SERVICE_DIR) && $(UV) run ruff format --check .
	cd $(SERVICE_DIR) && $(UV) run ruff check .
	cd $(SERVICE_DIR) && $(UV) run mypy --strict app tests
	cd $(SERVICE_DIR) && $(UV) run pytest --cov=app --cov-fail-under=$(COV_MIN) tests
	cd $(SERVICE_DIR) && $(UV) run bandit -q -r app
	cd $(SERVICE_DIR) && $(UV) run pip-audit --skip-editable
	@echo "check $(notdir $(SERVICE_DIR)): OK"

.PHONY: check-lib
check-lib: ## Format, lint, types, tests (>= 90% coverage), security scans for one Python LIB
	@[ -f "libs/$(LIB)/pyproject.toml" ] || { echo "Usage: make check-lib LIB=<name>  (one of: $(PY_LIBS))"; exit 2; }
	cd libs/$(LIB) && $(UV) sync --frozen
	cd libs/$(LIB) && $(UV) run ruff format --check .
	cd libs/$(LIB) && $(UV) run ruff check .
	cd libs/$(LIB) && $(UV) run mypy
	cd libs/$(LIB) && $(UV) run pytest --cov --cov-fail-under=90
	cd libs/$(LIB) && $(UV) run bandit -q -r src
	cd libs/$(LIB) && $(UV) run pip-audit --skip-editable
	@echo "check-lib $(LIB): OK"

.PHONY: check-tool
check-tool: ## Format, lint, types, tests, scans for one Python TOOL under tools/
	@[ -f "tools/$(TOOL)/pyproject.toml" ] || { echo "Usage: make check-tool TOOL=<name>  (one of: $(PY_TOOLS))"; exit 2; }
	cd tools/$(TOOL) && $(UV) sync --frozen
	cd tools/$(TOOL) && $(UV) run ruff format --check .
	cd tools/$(TOOL) && $(UV) run ruff check .
	cd tools/$(TOOL) && $(UV) run mypy
	cd tools/$(TOOL) && $(UV) run pytest --cov --cov-fail-under=80
	cd tools/$(TOOL) && $(UV) run bandit -q -r src
	cd tools/$(TOOL) && $(UV) run pip-audit --skip-editable
	@echo "check-tool $(TOOL): OK"

.PHONY: new-service
new-service: ## Generate services/NAME from templates/py-service (DOMAIN defaults to NAME without -service)
	@[ -n "$(NAME)" ] || { echo "Usage: make new-service NAME=<name>-service [DOMAIN=<domain>]"; exit 2; }
	@[ ! -e "services/$(NAME)/pyproject.toml" ] || { echo "services/$(NAME) already scaffolded"; exit 2; }
	cd templates/py-service && $(UV) run --frozen cookiecutter . --no-input -o ../../services -f service_name=$(NAME) domain=$(or $(DOMAIN),$(subst -,_,$(patsubst %-service,%,$(NAME))))
	cd services/$(NAME) && $(UV) lock

.PHONY: hello
hello: ## Generate the M0 exit-check service into .build/hello-service
	cd templates/py-service && $(UV) run --frozen cookiecutter . --no-input -o ../../.build -f
	cd .build/hello-service && $(UV) lock

.PHONY: check-template
check-template: ## Render templates/py-service and run the generated service's full checks
	cd templates/py-service && $(UV) sync --frozen && $(UV) run pytest

.PHONY: contracts
contracts: ## Validate contracts/ and reject N-1 breaking changes vs CONTRACTS_BASE (default origin/main)
	cd tools/contracts-check && $(UV) run --frozen python -m contracts_check --root ../.. --base $(CONTRACTS_BASE)

.PHONY: semgrep-test
semgrep-test: ## Test the project Semgrep rules against their annotated examples
	$(UV) run --frozen semgrep --test --metrics=off --disable-version-check \
		--config .semgrep/directupi.yaml .semgrep/directupi.py

.PHONY: semgrep
semgrep: semgrep-test ## SAST: project invariant rules (any finding fails) + registry rules (ERROR fails)
	$(UV) run --frozen semgrep scan --error --metrics=off --disable-version-check \
		--config .semgrep/directupi.yaml --exclude .semgrep --exclude research --exclude docs .
	$(if $(strip $(SEMGREP_REGISTRY)),$(UV) run --frozen semgrep scan --error --severity ERROR \
		--metrics=off --disable-version-check $(SEMGREP_REGISTRY) --exclude .semgrep --exclude research \
		--exclude docs .)

.PHONY: secrets-scan
secrets-scan: ## gitleaks over the whole git history
	@command -v gitleaks >/dev/null || { echo "gitleaks not installed: tools/ci/install-scanners.sh"; exit 2; }
	gitleaks git --redact --no-banner .

.PHONY: trivy-fs
trivy-fs: ## Trivy on the repo: dependency CVEs, secrets, Dockerfile/compose misconfig (HIGH/CRITICAL fail)
	@command -v trivy >/dev/null || { echo "trivy not installed: tools/ci/install-scanners.sh"; exit 2; }
	trivy fs --scanners vuln,secret,misconfig --severity HIGH,CRITICAL --exit-code 1 --ignore-unfixed \
		--skip-dirs research --skip-dirs .build --skip-dirs .dev --skip-files .env .
# .dev/ and .env hold the gitignored local-only secrets from `make dev-env`; gitleaks guards every commit.

.PHONY: scan-images
scan-images: ## Build and Trivy-scan every scaffolded service image (HIGH/CRITICAL fail)
	@for s in $(SCAFFOLDED); do \
		docker build -q -f services/$$s/Dockerfile -t directupi/$$s:ci . && \
		trivy image --severity HIGH,CRITICAL --exit-code 1 --ignore-unfixed directupi/$$s:ci || exit 1; \
	done
	@[ -n "$(SCAFFOLDED)" ] || echo "scan-images: no services scaffolded yet"

.PHONY: sbom
sbom: ## CycloneDX SBOM (JSON) per Python project into reports/sbom/
	@mkdir -p $(REPORTS)/sbom
	@for d in $(PY_PROJECTS); do \
		n=$$(basename $$d); \
		(cd $$d && $(UV) export --frozen --no-dev --no-hashes --no-emit-project \
			--no-emit-package directupi-common -q -o $(CURDIR)/$(REPORTS)/sbom/$$n.txt) && \
		$(UV) run --frozen cyclonedx-py requirements $(REPORTS)/sbom/$$n.txt \
			--of JSON -o $(REPORTS)/sbom/$$n.cdx.json && echo "sbom: $(REPORTS)/sbom/$$n.cdx.json" || exit 1; \
	done

.PHONY: check-all
check-all: lint ## Everything, as CI runs it (fails closed if a scanner is missing)
	@for l in $(PY_LIBS); do $(MAKE) check-lib LIB=$$l; done
	@for t in $(PY_TOOLS); do $(MAKE) check-tool TOOL=$$t; done
	$(MAKE) contracts
	$(MAKE) check-template
	@for s in $(SCAFFOLDED); do $(MAKE) check SERVICE=$$s; done
	$(MAKE) semgrep
	$(MAKE) secrets-scan
	$(MAKE) trivy-fs
	$(MAKE) scan-images
	$(MAKE) sbom

.PHONY: dev-env
dev-env: ## Create local-only .env and .dev/ secrets (random, gitignored); keeps an existing .env
	cd libs/py-common && $(UV) run --frozen python -m directupi_common.devenv --root ../..

.PHONY: up
up: ## Start the local stack (Postgres, NATS, Redis, Jaeger, Prometheus, Grafana)
	@[ -f .env ] || { echo "No .env: run make dev-env first"; exit 2; }
	$(COMPOSE) up -d --wait

.PHONY: down
down: ## Stop the local stack (keeps volumes)
	$(COMPOSE) --profile m0 down

.PHONY: e2e
e2e: ## End-to-end tests against the running compose stack (test mode only)
	cd tests/e2e && $(UV) sync --frozen && $(UV) run pytest

.PHONY: m0-exit
m0-exit: hello dev-env ## M0 exit check: hello-service in compose, write -> outbox -> NATS -> inbox, RLS on
	@[ -f .env ] || { echo "No .env: run make dev-env first"; exit 2; }
	$(COMPOSE) --profile m0 up -d --build --wait
	cd tests/e2e && $(UV) sync --frozen && $(UV) run pytest test_m0_exit.py

.PHONY: m1-exit
m1-exit: dev-env ## M1 exit check: test key through edge-gateway; revoked key refused within 1 s
	$(COMPOSE) --profile m1 up -d --build --wait
	cd tests/e2e && $(UV) sync --frozen && $(UV) run pytest -s test_m1_exit.py

.PHONY: m2-exit
m2-exit: dev-env ## M2 exit check: order -> simulator -> credit -> match -> paid for every docs/05 scenario
	$(COMPOSE) -f docker-compose.yml -f docker-compose.e2e.yml --profile m2 up -d --build --wait
	cd tests/e2e && $(UV) sync --frozen && $(UV) run pytest -s test_m2_exit.py

.PHONY: m3-exit
m3-exit: dev-env ## M3 exit check: signed webhook to the sample merchant app, ledger rows + append-only, security emails
	$(COMPOSE) -f docker-compose.yml -f docker-compose.e2e.yml --profile m3 up -d --build --wait
	cd tests/e2e && $(UV) sync --frozen && $(UV) run pytest -s test_m3_exit.py

.PHONY: migrate
migrate: _require-service ## Apply Alembic migrations for one SERVICE (local stack only)
	cd $(SERVICE_DIR) && $(UV) run alembic upgrade head
