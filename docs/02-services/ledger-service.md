# ledger-service

## 1. Purpose
Permanent, tamper-evident record of every payment-relevant fact and every security-relevant action. Not an
accounting ledger of our money (we hold none): a **fact ledger** for audits, disputes and incident forensics.

## 2. Model
- `ledger_entries`: `seq BIGSERIAL, merchant_id, livemode, entry_type, ref_id, payload_hash, payload (minimised),
  occurred_at, recorded_at, prev_hash, entry_hash`.
  `entry_hash = SHA-256(prev_hash || canonical_json(entry without entry_hash))`. Chain per (merchant_id, livemode).
- `audit_log`: same structure, chain per environment, for security events (logins, key changes, VPA changes,
  review decisions, admin actions, kill switch).
- **Anchoring:** every hour, the latest hash of every chain is written to S3 with Object Lock (compliance mode,
  7 years) and published as `ledger.anchor.created`.

## 3. Rules
- DB user has `INSERT, SELECT` only; triggers block `UPDATE/DELETE`; table owner role is not used at runtime.
- Consumes events idempotently (`event_id` unique).
- `GET /verify?merchant_id=…` recomputes the chain and compares with the last anchor; nightly job verifies all
  chains and pages on any mismatch.
- Payloads minimised: no full VPAs/phone numbers; use hashes and masked forms.

## 4. API
Read-only for dashboard (merchant's own entries, finance/owner roles) and admin-web; export as signed CSV.

## 5. Tests
Chain integrity, tamper detection (modify a row via superuser in test → verify fails), concurrent appends keep
chain linear (advisory lock per chain), anchor job.
