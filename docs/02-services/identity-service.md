# identity-service

## 1. Purpose and boundaries
Owns accounts, users, team membership and roles, dashboard sessions, 2FA, API keys (test/live, secret/publishable),
and issues the **internal JWTs** other services trust. Single source of truth for "who is calling".

## 2. API
Dashboard routes use the session cookie; unsafe methods also need `X-CSRF-Token` and `Origin` = dashboard origin.
"Step-up" = second factor within the last 10 minutes. The exact policy of every route is pinned by
`tests/integration/test_authz_and_timing.py`.

| Method | Path | Policy | Notes |
|---|---|---|---|
| POST | `/signup` | public, dashboard Origin | Email + password + business name; creates account (`mer_` id), owner user, `user.created`; always 202 (no enumeration) |
| POST | `/email/verify` | public, dashboard Origin | One-time token from the email link (24 h) |
| POST | `/login` | public, dashboard Origin | Password → `{challenge, next: enroll_2fa \| verify_2fa, methods}` (5-min challenge, 5 attempts) |
| POST | `/login/2fa/totp/enroll`, `/login/2fa/totp/confirm` | public, dashboard Origin | First login only (no factor yet): enrol TOTP; confirm returns 10 recovery codes once and the session |
| POST | `/login/2fa/webauthn/options` | public, dashboard Origin | Passkey assertion options for the challenge |
| POST | `/login/2fa` | public, dashboard Origin | `method`: `webauthn` (preferred) \| `totp` \| `recovery` → session |
| POST | `/logout`, `/sessions/revoke-all` | session | |
| POST | `/password/reset/request`, `/password/reset/confirm` | public, dashboard Origin | Generic responses; reset revokes every session |
| GET | `/me` | session | User, current merchant/mode/role, memberships, factor summary |
| POST | `/session` | session | Switch merchant and/or mode; rotates the session token |
| POST | `/2fa/step-up` (+ `/2fa/step-up/webauthn/options`) | session | Re-verify a factor; rotates the token with a fresh 2FA time |
| POST/DELETE | `/2fa/webauthn/register(/options)`, `/2fa/webauthn/{id}`, `/2fa/totp` | session + step-up | Add/remove factors; the last factor can't be removed |
| POST | `/2fa/recovery-codes` | session + step-up | Replace recovery codes |
| GET | `/team/members` | session | Members and pending invites of the current merchant |
| POST/PATCH/DELETE | `/team/members`, `/team/members/{user_id}`, `/team/invites/{id}` | `manage_team` + step-up | Invite by email (7-day link), change role, remove; see role rules |
| POST | `/invites/accept` | session | The signed-in user's email must match the invite |
| GET | `/api-keys` | `manage_api_keys` | Current mode's keys (prefix only, never the secret) |
| POST | `/api-keys` | `manage_api_keys` + step-up | Create (`sk` or `pk`, optional scopes and IP allowlist); **secret shown once**. Live mode refused (`merchant_not_live`) until the go-live checklist exists (M5) |
| POST | `/api-keys/{id}/roll` | `manage_api_keys` + step-up | New key; old key valid for the chosen grace (0–24 h) |
| DELETE | `/api-keys/{id}` | `manage_api_keys` + step-up | Revoke immediately (`apikey.revoked`) |
| POST | `/internal/introspect` | edge-gateway only | `{key, audience}` → `{active, key_id, merchant_id, livemode, kind, scopes, ip_allowlist, token, valid_until}` or `{active: false, reason: invalid \| revoked \| merchant_suspended}`; `revoked` only after the secret matched. The internal JWT for `audience` is minted in the same call (the separate `/internal/token` was folded in; dashboard-session minting arrives with the BFF in M4) |
| GET | `/internal/recipients` | notification-service only | `?merchant_id=&roles=owner,admin` -> `{data:[{user_id, email, role}]}` for active, email-verified members of that merchant with one of the roles. Guarded by its own `DU_NOTIFY_SERVICE_TOKEN` (the edge token does not work here and this one does not work on edge routes); emails are never logged |
| GET | `/internal/whoami` | internal JWT (any scope) | Echo of the verified caller; target of the M1 exit check through edge |
| GET | `/.well-known/jwks.json` | public | Internal JWT public keys (rotated every 30 days, 2 published) |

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

- **Role matrix** (approved 2026-12-01; `app/domain/roles.py`):

  | Action | owner | admin | developer | finance | viewer |
  |---|---|---|---|---|---|
  | Manage team and roles | ✓ | ✓ | | | |
  | Transfer ownership / close account | ✓ | | | | |
  | API keys, webhook endpoints | ✓ | ✓ | ✓ | | |
  | Payee VPA, adapter connections | ✓ | ✓ | | | |
  | Resolve attention cases | ✓ | ✓ | | ✓ | |
  | Read orders and payments | ✓ | ✓ | ✓ | ✓ | ✓ |
  | Exports and invoices | ✓ | ✓ | | ✓ | |
  | Merchant settings | ✓ | ✓ | | | |

  Only owners grant, change or remove the owner role; a team always keeps at least one owner; a member whose role
  changes or who is removed loses their sessions on that merchant.
- **Lockout** is counted per email hash from `login_attempts`, so an unknown email and a locked account behave the
  same. First 3 failures free, then 2^(n−3) s between attempts (max 30 s); 10 failures in 15 min lock for 15 min with
  one email notice; 50 failures per IP per 15 min across all accounts. Login does the same Argon2 work whether or not
  the account exists (statistical timing test).

## 3a. Decisions (M1, approved 2026-12-01)
- **Email** goes through an `EmailSender` port: SMTP to Mailpit locally, in-memory in tests, notification-service
  (SES) from M3. Links carry one-time tokens in the URL fragment, so emails are sent directly and never via events.
- **Encryption at rest** (emails, TOTP secrets, JWT signing keys): AES-256-GCM with AAD naming table, column and row
  (`directupi_common.crypto`), key from `DU_FIELD_KEY` locally; a KMS-backed key provider replaces it before live
  (M6/M7). Lookups use HMAC-SHA256 with a separate pepper (`DU_LOOKUP_PEPPER`); API-key secrets use
  `DU_API_KEY_PEPPER`.
- **Breached passwords**: offline HIBP range files in every non-local environment (`DU_BREACHED_PASSWORDS_DIR`,
  required outside local/test; missing range file = fail closed); a small bundled list in local/test.
- **Service-to-service auth** for `/internal/*`: a shared `DU_EDGE_SERVICE_TOKEN` (edge routes) or `DU_NOTIFY_SERVICE_TOKEN` (`/internal/recipients`), each constant-time compared, the two must differ and no
  ingress headers, until Linkerd authorization policies (M7).
- **RLS**: merchant-scoped tables (`api_keys`, `memberships`, `invites`, `accounts`, `idempotency_keys`) have
  policies; `api_keys` also matches exactly one key by `app.key_id` (introspection) and `memberships` the signed-in
  `app.user_id`, but writes always need the merchant scope. User-scoped tables (users, sessions, factors, tokens,
  attempts) have no tenant and no RLS: identity must find a user by email before anyone is authenticated.

## 4. Events
Publishes `user.created`, `user.login.succeeded/failed`, `apikey.created/rolled/revoked`, `security.two_factor.changed`
(renamed from `security.2fa.changed`: event names are lowercase letters per the envelope contract),
`security.session.anomaly`. All security events go to ledger audit log.

## 5. Failure modes
Sessions and login throttling live in Postgres (no Redis dependency in M1).
DB down → login unavailable (fail closed); existing internal JWTs valid until expiry.

## 6. Tests
Argon2 params; no user enumeration timing (statistical test); key format/parse fuzz; scope enforcement matrix
(role × endpoint); CSRF; session fixation; 2FA bypass attempts; JWT `alg` confusion, expired, wrong audience.
