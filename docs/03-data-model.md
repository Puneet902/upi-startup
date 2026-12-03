# 03. Data model

## 1. Conventions (all services)
- One Postgres 16 database per service; one runtime DB user per service with only the grants it needs; a separate
  migration user used only by the migration job.
- Every tenant table has `merchant_id TEXT NOT NULL`, `livemode BOOLEAN NOT NULL`, and an RLS policy:
  `USING (merchant_id = NULLIF(current_setting('app.merchant_id', true), '') AND livemode = NULLIF(current_setting('app.livemode', true), '')::bool)`
  (unset or reset settings compare as NULL: no rows, never an error).
  `libs/py-common` sets these with `SET LOCAL` at the start of each transaction. Cross-tenant jobs use a dedicated
  role with `BYPASSRLS`, only in worker processes, never in request handlers.
- IDs: `TEXT` prefixed ULIDs. Money: `BIGINT` paise with `CHECK (amount_paise > 0)`. Time: `timestamptz`.
- `created_at`, `updated_at` on mutable tables; `version INT` for optimistic locking where updates race.
- PII columns: store hash (`HMAC-SHA256` with a per-environment key) for lookups + masked form for display; full
  values only where strictly needed, encrypted with pgcrypto/app-level AES-GCM.
- Standard tables in every service (defined once in `libs/py-common`, `add_standard_tables`):
  `outbox(id = event_id, event_type, subject, payload jsonb = full envelope, created_at, next_attempt_at,
  published_at, attempts, last_error)` with a partial index on pending rows; `inbox(event_id PK, received_at)`;
  `idempotency_keys(key, merchant_id, livemode, request_hash, response jsonb, status_code, created_at,
  PRIMARY KEY(merchant_id, livemode, key))`, where `response`/`status_code` stay NULL until the request completes
  in the same transaction. `idempotency_keys` has the tenant RLS policy; `outbox` and `inbox` carry no tenant
  columns and no RLS (the relay reads across tenants; each event's envelope carries `merchant_id` + `livemode`).
- Tenant tables use `ENABLE` **and** `FORCE ROW LEVEL SECURITY`, so the policy also binds the table owner.
- Migrations: Alembic, expand → migrate → contract across separate releases (docs/09 §6).

## 2. order_db
```sql
CREATE TYPE order_status AS ENUM ('created','awaiting_payment','confirming','paid','expired',
                                  'cancelled','needs_attention');
CREATE TABLE orders (
  id TEXT PRIMARY KEY, merchant_id TEXT NOT NULL, livemode BOOLEAN NOT NULL,
  tr TEXT NOT NULL UNIQUE,                    -- our UPI transaction reference
  reference TEXT NOT NULL,                    -- merchant's reference
  amount_paise BIGINT NOT NULL CHECK (amount_paise BETWEEN 100 AND 50000000),
  payable_amount_paise BIGINT NOT NULL CHECK (payable_amount_paise >= amount_paise),
  currency CHAR(3) NOT NULL DEFAULT 'INR' CHECK (currency = 'INR'),
  payee_id TEXT NOT NULL, payee_vpa TEXT NOT NULL, payee_name TEXT NOT NULL,
  status order_status NOT NULL DEFAULT 'created',
  description TEXT, metadata JSONB NOT NULL DEFAULT '{}', return_url TEXT,
  checkout_token_hash BYTEA NOT NULL UNIQUE,
  expires_at timestamptz NOT NULL, paid_at timestamptz, match_id TEXT UNIQUE, utr TEXT UNIQUE,
  version INT NOT NULL DEFAULT 1, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX orders_ref_active ON orders(merchant_id, livemode, reference) WHERE status <> 'cancelled';
CREATE TABLE order_transitions (id BIGSERIAL PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
  from_status order_status, to_status order_status NOT NULL, cause_event_id TEXT, actor TEXT, at timestamptz NOT NULL DEFAULT now());
CREATE TABLE amount_slots (merchant_id TEXT, livemode BOOLEAN, base_amount_paise BIGINT, offset_paise SMALLINT
  CHECK (offset_paise BETWEEN 0 AND 99), order_id TEXT NOT NULL, released_at timestamptz,
  PRIMARY KEY (merchant_id, livemode, base_amount_paise, offset_paise) );   -- row deleted/released after grace
```
Allowed transitions are also enforced by a trigger on `orders` (defence in depth).

## 3. verification_db
```sql
CREATE TABLE raw_evidence (id TEXT PRIMARY KEY, merchant_id TEXT, livemode BOOLEAN, connection_id TEXT NOT NULL,
  adapter TEXT NOT NULL, source_event_id TEXT NOT NULL, body_encrypted BYTEA NOT NULL, body_sha256 BYTEA NOT NULL,
  signature_valid BOOLEAN NOT NULL, received_at timestamptz NOT NULL DEFAULT now(), delete_after timestamptz NOT NULL,
  UNIQUE (adapter, connection_id, source_event_id));
CREATE TABLE credits (id TEXT PRIMARY KEY, merchant_id TEXT NOT NULL, livemode BOOLEAN NOT NULL,
  connection_id TEXT NOT NULL, adapter TEXT NOT NULL, trust_tier TEXT NOT NULL,
  utr TEXT NOT NULL, amount_paise BIGINT NOT NULL CHECK (amount_paise > 0),
  payee_vpa_hash BYTEA NOT NULL, payee_vpa_masked TEXT NOT NULL, payer_vpa_masked TEXT,
  reference_tr TEXT, credited_at timestamptz NOT NULL, lookup_confirmed BOOLEAN NOT NULL DEFAULT false,
  payee_mismatch BOOLEAN NOT NULL DEFAULT false, conflict BOOLEAN NOT NULL DEFAULT false,
  evidence_ids TEXT[] NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (merchant_id, livemode, utr));
CREATE TABLE lookups (id TEXT PRIMARY KEY, order_id TEXT, connection_id TEXT, attempt SMALLINT CHECK (attempt BETWEEN 1 AND 3),
  scheduled_for timestamptz, done_at timestamptz, result TEXT, UNIQUE(order_id, attempt));
CREATE TABLE devices (id TEXT PRIMARY KEY, merchant_id TEXT, connection_id TEXT, public_key BYTEA, last_seq BIGINT,
  last_heartbeat_at timestamptz, integrity_verdict TEXT, revoked_at timestamptz);
```

## 4. matching_db
```sql
CREATE TABLE matches (id TEXT PRIMARY KEY, merchant_id TEXT NOT NULL, livemode BOOLEAN NOT NULL,
  order_id TEXT NOT NULL UNIQUE, credit_id TEXT NOT NULL UNIQUE, utr TEXT NOT NULL,
  method TEXT NOT NULL CHECK (method IN ('reference','unique_amount','manual')),
  trust_tier TEXT NOT NULL, decided_by TEXT NOT NULL, decided_at timestamptz NOT NULL DEFAULT now(),
  reversed_at timestamptz, UNIQUE (merchant_id, livemode, utr));
CREATE TABLE attention_cases (id TEXT PRIMARY KEY, merchant_id TEXT, livemode BOOLEAN,
  reason TEXT NOT NULL CHECK (reason IN ('unmatched_credit','ambiguous','amount_mismatch','late_payment',
     'duplicate_credit','needs_approval','security_review','cancelled_but_paid','conflict')),
  order_id TEXT, credit_id TEXT, status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','pending_checker','resolved')),
  maker_user_id TEXT, maker_decision JSONB, checker_user_id TEXT, resolution JSONB, created_at timestamptz DEFAULT now(),
  resolved_at timestamptz, CHECK (checker_user_id IS NULL OR checker_user_id <> maker_user_id));
CREATE TABLE utr_claims (id TEXT PRIMARY KEY, order_id TEXT NOT NULL, utr TEXT NOT NULL, ip_hash BYTEA,
  created_at timestamptz DEFAULT now(), outcome TEXT);
```

## 5. identity_db (summary)
`accounts(id = mer_, name, status)`, `users(email_hash, email_encrypted, password_hash, status, email_verified_at)`,
`memberships(merchant_id, user_id, role)`, `invites(email_hash, email_encrypted, role, token_hash, expires_at)`,
`email_tokens(token_hash, purpose, expires_at, used_at)`, `webauthn_credentials(id, public_key, sign_count)`,
`totp_secrets(secret_encrypted, last_used_step)`, `recovery_codes(code_hash, used_at)`,
`login_challenges(token_hash, attempts, expires_at)`, `sessions(token_hash, user_id, merchant_id, livemode, mfa_at,
ua_family, ip_hash, expires_at, last_seen_at, revoked_at)`, `api_keys(id, merchant_id, livemode, kind sk|pk, secret_hmac,
scopes, ip_allowlist, status, expires_at, rolled_to, last_used_at)`, `jwks_keys(kid, private_key_encrypted, public_jwk,
retired_at)`, `login_attempts(email_hash, ip_hash, success, at)`. Full DDL: `services/identity-service/migrations/`;
RLS rules: identity spec §3a. Runtime roles need `USAGE, SELECT` on sequences as well as table grants.

## 6. Other services (summary)
- merchant_db: `merchants`, `payees(vpa_encrypted, vpa_hash, name, status, verified_at, active_from)`, `connections`,
  `settings`, `allowed_domains`.
- ledger_db: `ledger_entries`, `audit_log`, `anchors` (docs/02 ledger).
- webhook_db: `endpoints(url, secret_encrypted, previous_secret_encrypted, events[], status)`, `deliveries(event_id,
  endpoint_id, attempt, status, response_code, next_attempt_at)`, unique (event_id, endpoint_id).
- notification_db: `templates`, `preferences`, `sends`.
- risk_db: `kyc_submissions`, `kyc_tiers`, `flags`, `abuse_reports`, `killswitch_state`, `rules`.
- billing_db: `plans`, `subscriptions`, `usage_counters(merchant_id, period, paid_count)`, `usage_events(order_id
  UNIQUE)`, `invoices`, `invoice_lines`.
- credential_db: `credentials(connection_id, version, ciphertext, encrypted_data_key, kms_key_arn, aad, created_at,
  shredded_at)`.

## 7. Retention
| Data | Retention |
|---|---|
| Orders, matches, credits (minimised) | 8 years (tax/audit) [CA to confirm], then delete |
| Raw adapter evidence | 180 days, then delete (hash stays in ledger) |
| Logs (application) | 180 days in India (CERT-In) |
| Audit log + ledger anchors | 7+ years, object-locked |
| Sessions, idempotency keys | 30 days / 24 h |
| Closed merchant PII | Deleted 90 days after closure unless legally required |
