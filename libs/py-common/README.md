# directupi-common (`libs/py-common`)

Shared building blocks for every DirectUPI Python service (docs/02-services/README.md). Import as
`directupi_common`. Check it with `make check-lib LIB=py-common` (90% coverage floor).

| Module | What it gives you | Rules it enforces |
|---|---|---|
| `settings` | `ServiceSettings` base class (env vars `DU_*`), `StrongSecret` field type, `load_settings()` | Refuses to start on missing/short/low-entropy/placeholder secrets; errors name the field, never the value; settings are frozen and unknown keys rejected |
| `logging` | `configure_logging()`, `log_context(request_id=, merchant_id=, livemode=)`, `redact()`, `redact_value()` | One JSON line per record with `request_id`, `merchant_id`, `livemode` always present; message, args, extras and tracebacks are redacted (API keys, webhook secrets, JWTs, bearer/basic tokens, `key=value` secrets, emails → `***@domain`, VPAs → `***@handle`, Indian phone numbers → `[PHONE]`, sensitive dict keys → `[REDACTED]`) |
| `errors` | `ApiError(code, message, param=)`, `CATALOGUE`, `internal_error()` | Only codes from docs/04 §5 can be raised; envelope matches docs/04; messages are redacted; 500s never carry exception text |
| `clock` | `Clock` protocol, `SystemClock`, `FakeClock`, `to_wire()`, `ensure_utc()` | UTC only, naive datetimes rejected, `Z` suffix on the wire |
| `ids` | `RandomIdGenerator`, `SequentialIdGenerator` (tests), `is_valid_id()`, `ulid_timestamp()` | Prefixed ULIDs from a closed prefix list (`mer ord crd mat whk evt key req`); add a prefix here and in the docs together. A service can register prefixes for objects only it owns with `extra_prefixes` (document them in its spec) |
| `db` | `TenantContext`, `tenant_session()`, `worker_session()`, `create_engine()`, `enable_tenant_rls_sql()` / `disable_tenant_rls_sql()`, `add_standard_tables()` | Every request transaction sets `app.merchant_id` + `app.livemode` (transaction-local) so RLS isolates tenant and mode; RLS policy uses ENABLE + FORCE; no context means no rows (fails closed) |
| `events` | `EventEnvelope`, `new_event()` | Envelope fields from docs/01 §4, strict validation, unknown fields rejected, subject `<test\|live>.<event_type>` |
| `outbox` | `add_event()`, `OutboxRelay` (`run_once`, `run(stop)`), `JetStreamPublisher` | Event row commits with the business change or not at all; relay claims rows with `SKIP LOCKED` (multi-replica safe), publishes with `Nats-Msg-Id` = event_id, retries with capped jittered backoff, stops a batch on failure to keep order, stores only redacted errors |
| `inbox` | `process_once(factory, event, handler)` | Handler effects and the inbox row commit together; duplicates are skipped; tenant events run under that tenant's RLS context |
| `idempotency` | `IdempotencyStore` (`begin` → `Proceed`/`Replay`, `complete`, `purge_expired`), `request_fingerprint()`, `validate_idempotency_key()` | Same key + same request replays; different request → 422 `idempotency_key_reused`; concurrent duplicates block then replay; failed requests don't burn the key; 24 h TTL |
| `auth` | `InternalJwtVerifier`, `InternalJwtSigner`, `InternalClaims`, `keys_from_jwks()`, `jwk_from_public_key()` | EdDSA only (`alg: none`/HS256 confusion rejected before signature check), audience = this service, issuer `identity-service`, ≤ 5 min lifetime, 5 s leeway, strict claims (unknown claims rejected), expiry checked against the injected clock |
| `web` | `create_app()`, `public()`, `cluster_internal()`, `require_scopes()`, `assert_routes_have_policy()`, `route_policies()`, `nats_ready_check()` | Every route declares a policy and a test enforces it; `X-Merchant-Id`/`X-Livemode` must match the token; `/healthz`, `/readyz` (checks run with timeouts, fail closed, no error text), `/metrics` (refused via proxies); request IDs (`req_`), security headers, error envelope for every failure, unknown fields → `unknown_field`, unmatched routes and methods → 404, no public OpenAPI/docs |
| `otel` | `setup_tracing()`, `make_tracer_provider()`, `instrument_app()`, `inject_trace_headers()`, `extract_trace_context()` | W3C trace context across HTTP and event headers; probes excluded from traces; ratio sampling |
| `consumer` | `handle_message()`, `run_consumer()`, `ensure_stream()` | Durable pull consumer with explicit ack; invalid envelopes dead-lettered at once; handler failures `nak` with backoff, then dead-letter to `dlq.<service>` after `max_deliver` (10) |
| `testing` | `temporary_database(admin_dsn, setup)` | Test-only: fresh database + NOSUPERUSER NOBYPASSRLS role, schema built by the caller (e.g. Alembic), dropped afterwards |
| `money` | `require_paise()`, `paise_to_rupee_str()`, `rupee_str_to_paise()`, `format_inr()` | Integer paise only: floats, Decimals, strings and bools rejected; rupee strings parsed without floats; amount range limits are left to the owning service |

## Running the integration tests
They need real Postgres (and NATS for the publisher tests). Either:
- have Docker available, and Testcontainers starts `postgres:16-alpine` and `nats:2.10-alpine`; or
- point them at running servers: `DU_TEST_PG_DSN=postgresql+asyncpg://<superuser>@<host>:<port>/postgres` and
  `DU_TEST_NATS_URL=nats://<host>:4222`.

Each run creates a throwaway database and a `NOSUPERUSER NOBYPASSRLS` role (random password) so RLS really applies,
then drops both. Without either source the tests **skip** locally and **fail** when `CI` is set.

## Not yet here
`require_role` and `require_recent_2fa` (docs/06 §3.2) need dashboard-session claims (role, 2FA time) that
identity-service defines in task M1.2; they are added then. Readiness for "migrations at expected head" is added
with the service template (M0.6), which owns Alembic.

## Known trade-offs
- The phone pattern also masks 10-digit numbers starting 6–9 (and `91`+10 digits) that are not phones, for example
  some 12-digit UTRs. Over-redaction is the safe failure; log UTRs in a dedicated field only if a spec requires it.
- Redaction is pattern-based. It is a safety net, not permission to log payloads: CLAUDE.md §5 still says never log
  adapter payloads, full VPAs or phone numbers.
