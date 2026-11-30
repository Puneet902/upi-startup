# 12. Tech stack and conventions

## 1. Stack
| Concern | Choice | Why |
|---|---|---|
| Backend language | Python 3.12 | Founder knows it; strong typing with mypy; fast with FastAPI |
| Web framework | FastAPI + Uvicorn (Gunicorn workers) | Async, Pydantic v2 validation, OpenAPI generation |
| Validation | Pydantic v2 (strict, `extra="forbid"`) | Boundary safety |
| DB | PostgreSQL 16 (RDS Multi-AZ) | Constraints, RLS, JSONB, advisory locks |
| ORM / migrations | SQLAlchemy 2.0 async + asyncpg, Alembic | Mature, typed |
| Events | NATS JetStream | Durable streams, simple ops, at-least-once with ack |
| Cache / limits | Redis 7 (ElastiCache, TLS) | Rate limiting, idempotency cache |
| Service mesh | Linkerd | Simple mTLS + authz policies |
| Orchestration | Kubernetes (EKS), Helm charts from one shared chart | Standard, scalable |
| GitOps / delivery | Argo CD + Argo Rollouts | Declarative deploys, canary + auto rollback |
| IaC | Terraform | Reviewable infra |
| Secrets | AWS Secrets Manager + External Secrets Operator, KMS | No secrets in git |
| Policy | Kyverno | Enforce image signing and pod security |
| Observability | OpenTelemetry, Prometheus, Grafana, Loki, Tempo, Alertmanager | Open, vendor-neutral |
| Flags | OpenFeature + flagd | Safe rollout |
| Frontend | React 18 + Vite + TypeScript strict + Tailwind | Founder knows it |
| Android | Kotlin, Jetpack, Room (encrypted), Keystore | Companion app |
| SDKs | TypeScript (Node ≥ 18), Python ≥ 3.9 | Most merchants |
| Email | Amazon SES (ap-south-1) | India region |
| Edge | Cloudflare (WAF, DDoS, CDN), AWS ALB | Security + performance |
| CI | `make` targets; GitHub Actions or self-hosted runner | Portable |

## 2. Monorepo layout
```
directupi/
  CLAUDE.md  README.md  Makefile  docker-compose.yml  .pre-commit-config.yaml
  docs/                       # this documentation
  contracts/
    openapi/public-v1.yaml    # public API (source of truth)
    openapi/internal/*.yaml   # internal APIs per service
    events/*.json             # JSON Schemas for every event + envelope
  libs/
    py-common/                # settings, logging+redaction, errors, auth, db+RLS, outbox, inbox, idempotency, otel, clock, ids, money
    ts-common/                # shared TS types generated from contracts
  services/
    edge-gateway/  identity-service/  merchant-service/  order-service/  verification-service/
    matching-service/  ledger-service/  webhook-service/  notification-service/  risk-service/
    billing-service/  credential-service/
      └─ each: app/{api,domain,adapters,repo,events,workers}/  migrations/  tests/{unit,integration,contract}/
               Dockerfile  pyproject.toml  README.md
  web/
    checkout-web/  dashboard-web/  admin-web/
  sdks/
    node/  python/
  mobile/
    companion-android/
  deploy/
    helm/service-chart/       # one shared chart
    envs/{dev,staging,prod}/  # values per service per env (GitOps source)
    terraform/{modules,envs}/
  templates/py-service/       # cookiecutter for new services
  runbooks/
  tools/                      # replay-dlq, verify-ledger, etc.
```

## 3. Service internal structure (hexagonal)
- `domain/`: pure logic, no I/O (state machine, matching rules, validation). Most unit tests live here.
- `api/`: FastAPI routers, request/response models, auth policies. Thin.
- `repo/`: DB access via SQLAlchemy; all queries tenant-scoped.
- `adapters/`: outbound clients (other services, providers) behind interfaces.
- `events/`: publishers (outbox) and consumers (inbox).
- `workers/`: schedulers, relays, sweeps (separate Deployment from the API).

## 4. Conventions
- Commits: Conventional Commits (`feat(order): …`, `fix(matching): …`). PRs small (< 400 lines changed preferred).
- Branches: `main` protected; feature branches; release tags `service/vX.Y.Z`.
- Versioning: SemVer per service and SDK; events carry `schema_version`.
- Naming: snake_case in Python/DB/JSON; camelCase only in TS SDK surface; events `domain.verb_past`.
- Docs: every service README links its spec; spec updated in the same PR as behaviour.
- Pre-commit: ruff, ruff-format, mypy, gitleaks, end-of-file, YAML/JSON check.
- Python packaging: **uv** (pinned in CI). Every Python project (root toolchain, each service, each lib) has a
  `pyproject.toml` and a committed `uv.lock`; the lockfile records sha256 hashes for every package, which is how
  we meet "pin exact versions with hashes". `make check` runs `uv sync --frozen`, so a stale lock fails CI.
- Shared lint/type rules live in the root `pyproject.toml` (ruff rule set, `mypy --strict`); services extend them.
  The pre-commit mypy hook (`tools/precommit_mypy.py`) runs each project's own pinned mypy via `uv`, so `uv` must be
  on `PATH` when committing.
- Line endings are LF everywhere (`.gitattributes`). On Windows, run `make` from WSL.
- New services come only from `make new-service NAME=<name>` (renders `templates/py-service`). The template's
  `notes` resource is an EXAMPLE of the write → outbox → relay → consumer → inbox path; replace it.
  `make check-template` renders the template and runs the generated service's full checks in CI.
