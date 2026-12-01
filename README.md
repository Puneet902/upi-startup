# DirectUPI

UPI payments straight into the merchant's own bank account, confirmed by a trusted source, with no gateway
holding the money. DirectUPI is **software**, not a payment gateway: we never receive, hold, pool, split or
settle funds.

This repository starts as a **documentation-first** project. Every service is specified here before any code
is written, so that Claude Code (or any engineer) can build the system one module at a time without guessing.

## Start here

| If you are… | Read |
|---|---|
| Claude Code, about to write code | [`CLAUDE.md`](CLAUDE.md) first, then the milestone in [`docs/13-build-plan.md`](docs/13-build-plan.md) |
| The founder / product owner | [`docs/00-product-overview.md`](docs/00-product-overview.md), [`docs/16-business-model.md`](docs/16-business-model.md) |
| An engineer joining | [`docs/01-architecture.md`](docs/01-architecture.md), [`docs/12-tech-stack-and-conventions.md`](docs/12-tech-stack-and-conventions.md) |
| Reviewing security | [`docs/06-security.md`](docs/06-security.md), [`docs/07-fraud-and-abuse.md`](docs/07-fraud-and-abuse.md) |

## Document map

| # | File | What it covers |
|---|---|---|
| — | [`CLAUDE.md`](CLAUDE.md) | Rules, invariants and workflow for AI-assisted development |
| 00 | [`docs/00-product-overview.md`](docs/00-product-overview.md) | Vision, users, scope, phases, what we will never do |
| 01 | [`docs/01-architecture.md`](docs/01-architecture.md) | Microservices, boundaries, communication, diagrams |
| 02 | [`docs/02-services/`](docs/02-services/) | One spec per service: responsibility, API, events, data, failure modes, tests |
| 03 | [`docs/03-data-model.md`](docs/03-data-model.md) | Database per service, tables, constraints, invariants |
| 04 | [`docs/04-api-spec.md`](docs/04-api-spec.md) | Public REST API v1, webhooks, errors, idempotency, versioning |
| 05 | [`docs/05-payment-flow.md`](docs/05-payment-flow.md) | End-to-end flow, state machine, matching rules, trust tiers |
| 06 | [`docs/06-security.md`](docs/06-security.md) | Threat model, controls per layer, secrets, tenancy, supply chain |
| 07 | [`docs/07-fraud-and-abuse.md`](docs/07-fraud-and-abuse.md) | Scam threat model, KYC tiers, banned categories, kill switch |
| 08 | [`docs/08-reliability.md`](docs/08-reliability.md) | Failure handling, outbox, sagas, retries, SLOs, observability |
| 09 | [`docs/09-environments-and-deployment.md`](docs/09-environments-and-deployment.md) | Our envs, customer test/live modes, CI/CD, canary, rollback |
| 10 | [`docs/10-testing-strategy.md`](docs/10-testing-strategy.md) | Unit, integration, contract, E2E, property, security, load, chaos |
| 12 | [`docs/12-tech-stack-and-conventions.md`](docs/12-tech-stack-and-conventions.md) | Stack, monorepo layout, coding standards |
| 13 | [`docs/13-build-plan.md`](docs/13-build-plan.md) | Step-by-step milestones with acceptance criteria |
| 14 | [`docs/14-developer-experience.md`](docs/14-developer-experience.md) | API-key setup, SDKs, quickstart, sandbox simulator |
| 15 | [`docs/15-compliance.md`](docs/15-compliance.md) | Legal gates turned into engineering constraints |
| 16 | [`docs/16-business-model.md`](docs/16-business-model.md) | Final pricing and how billing works |
| — | [`docs/adr/`](docs/adr/) | Architecture Decision Records |
| — | [`docs/glossary.md`](docs/glossary.md) | Terms (VPA, UTR, intent, MDR, TSP…) |
| — | [`research/`](research/) | The product discussion and fact-checked solution document this design came from |

## Status

- Phase: **build started.** Done: M0.1 (monorepo skeleton, Makefile, pre-commit, CODEOWNERS, PR template),
  M0.2 (`libs/py-common`: settings, logging + redaction, errors, clock, IDs, money), M0.3 (`libs/py-common`: DB
  session + RLS, outbox + relay, inbox, idempotency). M0.4 (`libs/py-common`: internal JWT, route policies, health/metrics, request IDs, OTel). M0.5 (`contracts/`: event envelope schema, OpenAPI skeleton,
  `make contracts` validation + N−1 compatibility). M0.6 (`templates/py-service`, docker compose, `make new-service`, `make m0-exit`). M0.7 (`make check-all` CI: Semgrep project rules, gitleaks, Trivy, SBOMs). **M0 complete**:
  `make m0-exit` and `make check-all` pass. **M1 complete** (identity-service, edge-gateway):
  `make m1-exit` passes (revoked key refused in ~0.4 s). Next: M2 (merchant, orders, test mode).

## Local setup

Needs Python 3.12, [uv](https://docs.astral.sh/uv/), GNU make and Docker (on Windows, use WSL).

```
make bootstrap                       # dev toolchain from uv.lock + pre-commit hooks
make dev-env                         # local-only .env and .dev/ secrets (random, gitignored)
make up                              # Postgres, NATS, Redis, Jaeger (:16686), Prometheus (:9090), Grafana (:3000)
make new-service NAME=order-service  # scaffold a service from templates/py-service
make m0-exit                         # build + run the generated hello-service and its end-to-end check
make m1-exit                         # identity + edge in compose: test key through edge, revocation < 1 s
make help                            # everything else
```
- Launch gates (must pass before live money, see [`docs/15-compliance.md`](docs/15-compliance.md)):
  G1 bank/PhonePe written OK · G2 fintech lawyer opinion · G3 external VAPT.
