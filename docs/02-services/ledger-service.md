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

## 6. Implementation decisions (M3.2)
- **Hash definition:** `entry_hash = SHA-256(prev_hash || canonical_json(entry))`; the entry is `merchant_id, livemode,
  entry_type, ref_id, source_event_id, payload_hash (hex), payload (minimised), occurred_at, recorded_at`. `seq` and
  `entry_hash` are excluded (`seq` is a DB sequence with gaps; order is bound by `prev_hash`). Timestamps are
  truncated to milliseconds before storing and hashed as `to_wire` strings. Canonical JSON: sorted keys, no
  whitespace, UTF-8, integers only (floats are rejected). Genesis `prev_hash` = 32 zero bytes. Golden vector in
  `tests/unit/test_chain.py`.
- **Chains:** `ledger:<merchant_id>:<true|false>` and `audit`. Appends take
  `pg_advisory_xact_lock(hashtextextended(<chain key>, 0))`, read `chain_heads`, insert, move the head. A unique
  `(merchant_id, livemode, prev_hash)` makes forks impossible; `source_event_id` is unique per table.
- **Append-only:** row triggers (UPDATE/DELETE) and statement triggers (TRUNCATE) on `ledger_entries`, `audit_log`,
  `anchors`; `chain_heads` may be updated but not deleted/truncated; UPDATE/DELETE/TRUNCATE revoked from PUBLIC and
  every non-owner role in migration 0001.
- **Routing:** `ledger_entries` = every `order.*`, `credit.observed`, `match.*`, `payee.*`, `merchant.created|updated`.
  `audit_log` = `user.*`, `apikey.*`, `security.*`, `match.review_resolved`, `payee.*`, `webhook.endpoint.disabled`,
  `ledger.verification.failed`. Minimisation allowlists live in `app/domain/minimise.py`.
- **Anchors:** hourly; one object per batch of up to 2000 changed chains, key
  `anchors/<env>/<YYYY>/<MM>/<DD>/<HH>-<run id>[-<part>].json`, S3 Object Lock COMPLIANCE for 7 years; `anchors` rows
  and `ledger.anchor.created` are written only after the store accepted the object.
- **Verify:** `verify_chain` recomputes from genesis and compares with `chain_heads` and the latest anchor. `GET /verify`
  returns the documented fields plus `anchor_mismatch` and `head_mismatch`. Nightly job verifies all chains and emits
  `ledger.verification.failed` (environment-wide events: `merchant_id` null, `livemode` false).
- **Deferred to M4 (dashboard):** signed CSV export. Admin-web access to the audit log (no API yet).
