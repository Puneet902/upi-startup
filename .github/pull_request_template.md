## What and why

<!-- Build plan task (e.g. M2.2) and a short description. Link the spec section this implements. -->

Task: M_._
Spec: docs/02-services/____.md §_

## How it was tested

<!-- Commands run, new tests, failure cases covered. Say what was NOT verified. -->

- [ ] `make check SERVICE=...` green (paste summary)
- [ ] Not verified:

## Invariants (CLAUDE.md §2): a "no" or "unsure" blocks merge

- [ ] No code path moves money (no payouts, refunds, transfers, collect requests, VPA creation)
- [ ] Orders reach `paid` only from a verified confirmation source
- [ ] Money is integer paise end to end
- [ ] State changes are idempotent and enforced by the database
- [ ] `livemode` carried on every new row, key, event and cache entry; test and live cannot cross
- [ ] Ledger / audit log untouched, or changes are append-only
- [ ] Fails closed when a dependency or check is unavailable

## Security checklist (docs/06 §5)

- [ ] New input validated and size-limited
- [ ] Route has explicit auth policy; authz test added
- [ ] Tenant filter + RLS covers new queries
- [ ] No secrets/PII in logs, errors, events
- [ ] New outbound call: timeout, retries policy, SSRF guard if URL is user-influenced
- [ ] Threat model row added if new boundary/secret
- [ ] Migrations safe and reversible

## Definition of done (CLAUDE.md §6)

- [ ] Spec / API / events / data model docs updated in this PR (or not affected)
- [ ] Coverage floor met (90% critical services, 80% elsewhere)
- [ ] Metrics, logs, traces and alerts for new paths
- [ ] New dependencies listed below with a reason (pinned with hashes)

New dependencies:
