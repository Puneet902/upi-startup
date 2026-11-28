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

# `SERVICE=order` and `SERVICE=order-service` both work; `edge-gateway` has no -service suffix.
SERVICE_DIR = $(firstword $(wildcard services/$(SERVICE)-service services/$(SERVICE)))

# Coverage floors from CLAUDE.md §6.
CRITICAL := order-service matching-service verification-service ledger-service identity-service
COV_MIN   = $(if $(filter $(notdir $(SERVICE_DIR)),$(CRITICAL)),90,80)

.PHONY: help
help: ## List targets
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-16s\033[0m %s\n",$$1,$$2}'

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

.PHONY: contracts
contracts: ## Validate contracts/ and reject N-1 breaking changes vs CONTRACTS_BASE (default origin/main)
	cd tools/contracts-check && $(UV) run --frozen python -m contracts_check --root ../.. --base $(CONTRACTS_BASE)

.PHONY: check-all
check-all: lint ## Everything, as CI runs it
	@for l in $(PY_LIBS); do $(MAKE) check-lib LIB=$$l; done
	@for t in $(PY_TOOLS); do $(MAKE) check-tool TOOL=$$t; done
	$(MAKE) contracts
	@for s in $(SCAFFOLDED); do $(MAKE) check SERVICE=$$s; done
	@[ -n "$(SCAFFOLDED)" ] || echo "No services scaffolded yet; only repo-wide hooks ran."
	@echo "NOTE: Semgrep, Trivy and SBOM stages are added to check-all in task M0.7."

.PHONY: up
up: ## Start the local stack with docker compose
	@[ -f docker-compose.yml ] || { echo "docker-compose.yml arrives in task M0.6"; exit 2; }
	$(COMPOSE) up -d --wait

.PHONY: down
down: ## Stop the local stack (keeps volumes)
	@[ -f docker-compose.yml ] || { echo "docker-compose.yml arrives in task M0.6"; exit 2; }
	$(COMPOSE) down

.PHONY: e2e
e2e: ## End-to-end tests against the compose stack (test mode only)
	@[ -d tests/e2e ] || { echo "E2E suite arrives in milestone M2"; exit 2; }
	$(UV) run pytest tests/e2e

.PHONY: migrate
migrate: _require-service ## Apply Alembic migrations for one SERVICE (local stack only)
	cd $(SERVICE_DIR) && $(UV) run alembic upgrade head
