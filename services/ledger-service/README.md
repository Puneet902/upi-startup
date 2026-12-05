# ledger-service

Append-only, hash-chained fact ledger (`ledger_entries`, one chain per merchant and mode) and security audit log
(`audit_log`, one chain per environment), anchored hourly to S3 Object Lock. Consumes payment and security events,
stores minimised payloads plus the SHA-256 of the full payload, and exposes read-only `GET /verify` and
`GET /ledger-entries` for owner/finance users.

Spec (the contract): [docs/02-services/ledger-service.md](../../docs/02-services/ledger-service.md)

- API/process: `uvicorn app.main:build_app --factory`; worker (relay, consumers, anchor + nightly verify jobs):
  `python -m app.workers.main`.
- Settings: `DU_DATABASE_URL`, `DU_INTERNAL_JWKS_URL` (or `DU_INTERNAL_JWKS`), `DU_S3_BUCKET`, optional
  `DU_S3_ENDPOINT_URL` (MinIO), `DU_S3_REGION` (default `ap-south-1`), `DU_S3_ACCESS_KEY_ID` /
  `DU_S3_SECRET_ACCESS_KEY` (both or neither; neither = the pod's IAM role).
- Checks: `uv run ruff check . && uv run mypy --strict app tests && uv run bandit -q -r app &&
  DU_TEST_PG_DSN=... uv run pytest --cov=app --cov-fail-under=90 tests`.
