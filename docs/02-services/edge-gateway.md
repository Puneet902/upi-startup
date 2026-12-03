# edge-gateway

## 1. Purpose
The only public API entry (`api.directupi.in`, name TBD). Authenticates, rate-limits, enforces idempotency
semantics, validates request size/shape at the edge, attaches an internal JWT, routes to services, and shapes
errors consistently. Holds no business data.

## 2. Responsibilities
1. **TLS** terminates at Cloudflare and again at ALB (Full Strict); HSTS preload on all public hosts.
2. **Auth:** `Authorization: Bearer du_…` → introspect with identity-service (cache 60 s in Redis keyed by
   `key_id` + hash; revocation publishes `apikey.revoked` which purges cache immediately). Dashboard calls use the
   session cookie via the dashboard BFF routes.
3. **Mode enforcement:** key `livemode` is the only source of mode. Any `livemode` in the body is ignored.
4. **Rate limits** (Redis sliding window; per key and per IP):
   - Default: 100 req/s per live key, 25 req/s per test key; `POST /v1/orders` 50/s per key.
   - Unauthenticated: 10 req/min per IP. Callback routes: per adapter IP limits.
   - 429 with `Retry-After` and `X-RateLimit-*` headers.
5. **Idempotency:** `Idempotency-Key` required on all POST that create/modify. Stored in Redis (24 h) with request
   hash → response; mismatch → 422. The owning service also stores keys in its DB (defence in depth).
6. **Validation:** max body 32 KB (callbacks 64 KB), JSON only, UTF-8, depth ≤ 5, reject unknown top-level fields.
7. **Headers:** `X-Request-Id` (generated if absent, echoed), strips any inbound `X-Merchant-Id`, `X-Internal-*`.
8. **API versioning:** URL major version `/v1`; optional `DirectUPI-Version: 2026-12-01` date header for
   non-breaking behaviour pinning.
9. **Routing table** declared in config, reviewed in PRs; unknown routes → 404.

## 2a. Implementation notes (M1)
- **Routing table**: `services/edge-gateway/app/routes.yaml` (method, path, upstream, upstream path, `secret`,
  `secret_or_publishable` or `public`, scopes, allowed body fields, optional per-route rate limit, timeout). M1 ships one route,
  `GET /v1/whoami` → identity-service `/internal/whoami`, used by the exit check; M2 adds the order routes.
- **Introspection cache**: Redis hash `edge:{test|live}:intro:{key_id}`, one field per `sha256(raw key):audience`,
  TTL 60 s (capped at the end of a roll grace period). `apikey.revoked` (via the `edge-revocations` worker on the
  SECURITY stream) deletes the hash; the raw key is never stored. identity-service mints the internal JWT for the
  route's upstream in the same introspection call.
- **Forwarded headers** are an allowlist (`content-type`, `accept`, `idempotency-key`, `directupi-version`,
  `user-agent`); `authorization`, `x-request-id`, `x-merchant-id` and `x-livemode` are set by the edge from the key.
  Responses pass only `content-type` and `retry-after` plus `X-RateLimit-*`.
- **Errors added**: `request_too_large` (413), `secret_key_not_allowed_in_browser` (403, secret key with an
  `Origin` header), `idempotency_request_in_progress` (409, duplicate while the first request is in flight).
  `insufficient_scope` (403) is returned when a key's scopes don't cover the route.
- **Client IP** for allowlists and per-IP limits comes from `X-Forwarded-For` counted from the right by
  `DU_TRUSTED_PROXY_HOPS` (0 = the TCP peer), so a client can't spoof it by prepending entries.
- Rate limits use a two-bucket sliding window (`INCR` + weighted previous bucket); Redis errors fall back to
  per-pod limits at 50 %.

## 2b. Threat notes: public routes
Public routes are unauthenticated input. They are bounded by per-IP limits, the body field allowlist, JSON-only and
the 32 KB cap, and expose nothing without the token. Token entropy (>= 256 bits) and per-token abuse limits are
order-service's job; the edge cannot compensate for guessable tokens.

## 3. Failure modes
identity-service down → serve cached introspection (≤ 60 s old) for existing keys; new/unknown keys → 503.
Redis down → in-memory per-pod rate limiting at 50% of normal limits; idempotency falls through to service DB.
Upstream timeout → 504 with request id; never retry non-idempotent requests.

## 4. Tests
Auth matrix (missing/malformed/revoked/test-vs-live/publishable-on-secret-route), rate-limit accuracy, header
stripping, body limits, idempotency replay/mismatch, fuzzing with schemathesis against the OpenAPI spec.
