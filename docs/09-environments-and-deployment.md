# 09. Environments, deployment and rollback

There are two different meanings of "environment". Keep them apart.

| | Meaning | Examples |
|---|---|---|
| **Platform environments** | Where *our* code runs | local, dev, staging, prod |
| **Customer modes** | What a *merchant* uses inside prod | test mode, live mode |

## 1. Customer modes (inside production)

| | Test mode | Live mode |
|---|---|---|
| Keys | `du_test_sk_…`, `du_test_pk_…` | `du_live_sk_…`, `du_live_pk_…` |
| Available | Immediately after sign-up (T0) | After KYC T1 + verified payee + connected adapter |
| Confirmation source | Simulator only | PhonePe / bank / companion (simulator refused) |
| Money | None | Real, merchant's own bank |
| Data | `livemode=false` rows, `test.*` subjects | `livemode=true` rows, `live.*` subjects |
| Webhooks | Separate test endpoints | Separate live endpoints |
| Billing | Free, not metered | Metered |
| UI | Orange TEST banner everywhere, checkout watermark | Normal |

Isolation is enforced by: key → mode at the edge (only source of truth), `livemode` in every row and RLS policy,
separate NATS subjects, separate webhook endpoints and secrets, separate Redis key prefixes, adapter registry that
refuses the simulator in live mode, and tests that try every cross-mode access and expect 404.

**Simulator scenarios** (dashboard buttons + `POST /v1/test/simulations`): `paid`, `paid_wrong_amount`,
`paid_late`, `paid_twice`, `callback_lost` (found by sweep), `callback_forged`, `adapter_down` (5 min),
`payee_mismatch`. Lets merchants test every branch of their integration before going live.

**Go-live checklist** (shown in dashboard, all must be green): KYC T1, payee verified + active, adapter connected and
healthy, live webhook endpoint added and test event acknowledged, a ₹1 real payment confirmed end-to-end, team 2FA.

## 2. Platform environments

| Env | Purpose | Data | Adapters | Access |
|---|---|---|---|---|
| local | Developer laptop, `docker compose` | Fake | Simulator, recorded fixtures | Developer |
| dev | Shared integration, auto-deploy from `main` | Fake, reset weekly | Simulator, provider sandboxes | Team |
| staging | Prod-like (same Terraform modules, smaller sizes) | Synthetic, never real merchant data | PhonePe UAT / bank UAT | Team; changes only via GitOps |
| prod | Customers | Real | Real (live) + simulator (test mode) | Break-glass only |

Separate AWS accounts per environment (AWS Organizations), separate KMS keys, separate secrets, separate Cloudflare
zones/hostnames (`*.dev.`, `*.staging.`). No prod data copies to lower environments, ever.

## 3. CI/CD pipeline

The whole pipeline up to the image scan is `make check-all` (see `.github/workflows/ci.yml`, which only installs
the pinned scanners with `tools/ci/install-scanners.sh` and runs it). Project Semgrep rules live in
`.semgrep/directupi.yaml` with tests in `.semgrep/directupi.py`; they encode CLAUDE.md invariants (integer paise,
no TLS bypass, no string-built SQL, pinned JWT algorithms, UTC only). Image signing, push and deploy stages are
added with the infrastructure in M7.

```
PR opened
  └─ CI: format · lint · type-check · unit · integration (Testcontainers) · contract tests · SAST · dep audit ·
         secret scan · build image · Trivy · SBOM · OpenAPI/event-schema compatibility check
merge to main
  └─ build once → image tagged with git SHA → cosign sign → push to ECR
  └─ Argo CD auto-sync to dev → E2E suite (test mode) → synthetic checks
release (tag vX.Y.Z or promotion PR)
  └─ same image digest promoted to staging → E2E + DAST (ZAP) + load smoke → manual approval (2 people)
  └─ promoted to prod via Argo Rollouts canary (below)
```
Rule: **build once, promote the same digest**. Environment differences live only in config (Helm values per env).

CI provider: GitHub Actions when available (currently blocked by account billing), otherwise a self-hosted runner or
another CI. All pipeline steps are `make` targets so they run identically anywhere.

## 4. Progressive delivery (prod)
Argo Rollouts canary per service:
1. 5% traffic (and for event consumers: canary pod joins consumer group with weight via partitioned subjects or a
   single canary replica) for 10 min.
2. Automated analysis (Prometheus): 5xx rate ≤ baseline + 0.5%, p95 latency ≤ baseline × 1.2, no increase in
   `illegal_transition_total`, `signature_failure_total` (unexpected), DLQ rate, webhook failure rate; synthetic
   check passing.
3. 25% → 10 min → analysis; 50% → 10 min → analysis; 100%.
4. Any analysis failure → **automatic rollback** to the previous ReplicaSet, page on-call.
Critical services (order, verification, matching, ledger, identity, credential) deploy **one at a time**, never
together, and never on Friday after 14:00 IST or during peak windows (10:00–13:00, 17:00–21:30 IST).

## 5. Rollback conditions and procedure
| Condition | Action |
|---|---|
| Canary analysis fails | Automatic rollback (Argo Rollouts) |
| Error-budget burn rate > 14× (1 h window) after full rollout | On-call runs `argo rollouts undo <svc>`; < 5 min |
| Any suspected false-paid / illegal transition | Immediate rollback + freeze deploys + SEV-1 |
| Bad config | Revert the GitOps commit; Argo syncs |
| Bad feature (not code) | Turn off feature flag (OpenFeature/flagd), no deploy needed |
| Bad migration | Never roll back schema in place: migrations are expand/contract, so the previous app version still works with the expanded schema; forward-fix the migration |
| Data damage | Stop affected consumers (flag), PITR restore to a new instance, reconcile from ledger + stream, cut over |

Every service must stay compatible with **N−1** of its neighbours (API and events), so rolling back one service never
breaks another. Contract tests enforce this.

## 6. Database migrations (expand → migrate → contract)
1. **Expand** release: add new columns/tables (nullable or with defaults), dual-write in code. Old code still works.
2. **Migrate**: backfill in batches (idempotent job), verify.
3. **Contract** release (later, after the new version is stable for ≥ 7 days): remove old columns/code.
Rules: no `DROP`/`RENAME` in the same release that stops using a column; long backfills run as Jobs, not in the
migration; migrations run as a pre-sync Argo hook with the migration DB user; every migration tested on a copy of the
staging schema in CI.

## 7. Feature flags
OpenFeature SDK + flagd (self-hosted). Flags have owner, expiry date, default = off/safe. Used for: new adapters, new
matching rules (shadow mode first: compute decision, log, don't act), UI features, kill switches for subsystems
(e.g. `verification.phonepe.enabled`).

## 8. Infrastructure as code
Terraform modules: network, eks, rds, elasticache, nats, kms, secrets, s3, cloudflare, observability. Plans run in CI
and are applied only after review; state in S3 with DynamoDB locking, per-account. Drift detection nightly.

## 9. Making setup simple for merchants (summary; detail in docs/14)
Sign up → test keys instantly → `npm i @directupi/node` → create order → simulate payment → receive webhook.
Go live: complete KYC, add payee VPA, connect PhonePe (guided), flip to live keys. No servers for the merchant.
