# identity-service

## 1. Purpose and boundaries
Owns accounts, users, team membership and roles, dashboard sessions, 2FA, API keys (test/live, secret/publishable),
and issues the **internal JWTs** other services trust. Single source of truth for "who is calling".

## 2. API
| Method | Path | Notes |
|---|---|---|
| POST | `/signup` | Email + password; creates account (merchant shell via event) and owner user; email verification required |
| POST | `/login` | Returns pre-2FA challenge; then `/login/2fa` → session |
| POST | `/login/2fa` | TOTP or WebAuthn; WebAuthn preferred |
| POST | `/logout`, `/sessions/revoke-all` | |
| POST | `/password/reset/request`, `/password/reset/confirm` | Generic responses (no account enumeration) |
| GET/POST/DELETE | `/team/members` | Invite by email; roles: owner, admin, developer, finance, viewer |
| POST | `/api-keys` | Create key for a mode; **secret shown once**; requires recent 2FA |
| POST | `/api-keys/{id}/roll` | New key; old key valid for chosen grace (0–24 h) |
| DELETE | `/api-keys/{id}` | Revoke immediately |
| POST | `/internal/introspect` | Edge only: key → {key_id, merchant_id, livemode, kind, scopes, status} |
| POST | `/internal/token` | Mints internal JWT for a verified principal |
| GET | `/.well-known/jwks.json` | Internal JWT public keys (rotated every 30 days, 2 active) |

## 3. Rules
- **Passwords:** Argon2id (m=64 MB, t=3, p=1), min 12 chars, checked against a breached-password list (k-anonymity
  offline list), no composition rules. Rate-limit and progressive delay per account and IP; lock after 10 failures
  for 15 min with email notice.
- **2FA mandatory** for all dashboard users before any live-mode action. WebAuthn (passkeys/hardware keys) or TOTP;
  10 single-use recovery codes (hashed).
- **Sessions:** opaque random token in `__Host-` cookie, `Secure; HttpOnly; SameSite=Strict`; 12 h absolute,
  30 min idle; bound to user agent family; rotated on privilege change. CSRF: double-submit token + Origin check.
- **Step-up auth** (recent 2FA ≤ 10 min) for: creating/rolling keys, changing payee VPA, adding webhook endpoints,
  resolving attention cases, team role changes, disabling 2FA, connecting adapters.
- **API keys:** format `du_{test|live}_{sk|pk}_{key_id}_{secret}`; secret is 32 random bytes base62; stored as
  HMAC-SHA256(secret, server pepper from Secrets Manager); lookup by `key_id`, constant-time compare.
  Publishable keys (`pk`) can only create checkout views/read single order status. Keys can be restricted by IP
  allowlist and scopes.
- **Internal JWT:** EdDSA (Ed25519), 5-min TTL, claims `{sub, merchant_id, livemode, actor_type, scopes, aud, jti}`.
- Leaked-key protection: register key prefix pattern with GitHub secret scanning partner program [later];
  auto-revoke on confirmed leak, notify owner.

## 4. Events
Publishes `user.created`, `user.login.succeeded/failed`, `apikey.created/rolled/revoked`, `security.2fa.changed`,
`security.session.anomaly`. All security events go to ledger audit log.

## 5. Failure modes
Redis down → sessions validated from DB (slower), rate limiting falls back to per-pod in-memory limits (stricter).
DB down → login unavailable (fail closed); existing internal JWTs valid until expiry.

## 6. Tests
Argon2 params; no user enumeration timing (statistical test); key format/parse fuzz; scope enforcement matrix
(role × endpoint); CSRF; session fixation; 2FA bypass attempts; JWT `alg` confusion, expired, wrong audience.
