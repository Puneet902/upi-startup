# 06. Security

## 0. Honest goal
No system is unhackable. Our goal is **defence in depth**: assume any single control can fail, make sure no single
failure can (a) mark an unpaid order paid, (b) redirect a merchant's money, (c) leak another tenant's data or
secrets, or (d) go unnoticed. Target standard: **OWASP ASVS 4.0 Level 2** for all services, **Level 3** for
identity, order, verification, matching, ledger and credential services. External VAPT before launch and yearly,
plus after major changes; public bug bounty after launch.

## 1. What attackers want, and the controls that stop them

| # | Attacker goal | Main controls (layered) |
|---|---|---|
| A1 | Get goods without paying (fake "paid") | Paid only from verified sources (CLAUDE.md inv. 2); signed callbacks + lookup confirmation; UTR uniqueness; trust caps; no client-side trust; checkout status from server only |
| A2 | Redirect merchant's money to attacker VPA | Payee VPA change needs step-up 2FA + 24 h cooling + notifications to all admins; payee verification; payee mismatch → security review; VPA shown to payer on checkout |
| A3 | Take over a merchant account | Mandatory 2FA (WebAuthn preferred), Argon2id, breached-password check, rate limits/lockouts, session hardening, new-device alerts, step-up for sensitive actions |
| A4 | Steal API keys / webhook secrets | Shown once, HMAC-stored, scoped, IP allowlists, roll/revoke, leak detection, never logged |
| A5 | Read/modify other tenants' data | `merchant_id` filter + Postgres RLS + 404 on foreign IDs + authz tests per endpoint + IDs unguessable (ULID + checks, never rely on secrecy) |
| A6 | Steal adapter credentials | credential-service only, KMS envelope encryption, dedicated CMK, no human decrypt, no raw secret leaves service |
| A7 | Forge or replay adapter callbacks | Signature verification, timestamp window, nonce store, IP allowlists where offered, lookup confirmation |
| A8 | Inject (SQLi, XSS, SSRF, deserialisation, template injection) | ORM/parameterised queries only, Pydantic validation, output encoding, strict CSP + Trusted Types, SSRF guards on webhooks & proxy, no pickle/yaml.load, sandboxed templates |
| A9 | DoS / cost attacks | Cloudflare DDoS/WAF/bot rules, per-key/IP rate limits, body limits, timeouts, autoscaling with caps, queue backpressure |
| A10 | Insider abuse | Least privilege, no standing prod access, just-in-time access with approval, maker-checker in admin-web, immutable audit log, PII masked by default |
| A11 | Supply-chain compromise | Pinned + hashed deps, Dependabot/Renovate, pip-audit/npm audit, SBOM (Syft), image scanning (Trivy), signed images (cosign) verified by admission policy, provenance (SLSA L2+) |
| A12 | Abuse platform for scams | docs/07: KYC tiers, banned categories, abuse lane, kill switch, velocity rules |
| A13 | Compromise companion device | Low trust tier, ₹2,000 cap, signed events + seq, Play Integrity, remote revoke |

## 2. Threat modelling process
STRIDE per service and per trust boundary (docs/01 §8). Every new endpoint, input, secret or boundary adds a row to
`docs/security/threat-model.md` (create on first change) with: asset, threat, control, test. Reviewed in PR.

## 3. Controls by layer

### 3.1 Edge and network
- Cloudflare: WAF (OWASP core + custom rules for our routes), rate limiting, bot fight, TLS 1.2+ only, HSTS preload,
  only Cloudflare IPs can reach the ALB (security group + authenticated origin pulls / mTLS).
- VPC: private subnets for everything except ALB/NAT; no public IPs on nodes or DBs; VPC endpoints for AWS services;
  egress allowlist through NAT + proxy for adapter hosts.
- Kubernetes NetworkPolicies: default deny; explicit allow per service pair (from the service map).
- Linkerd mTLS for all pod-to-pod traffic; authorization policies per service identity.

### 3.2 Application
- Input: Pydantic strict models, `extra="forbid"`, length/format limits, normalisation before validation.
- AuthN/AuthZ: centralised in `libs/py-common` (`require_scopes`, `require_role`, `require_recent_2fa`);
  every route declares its policy; a test enumerates all routes and fails if any route lacks a policy
  (`directupi_common.web.assert_routes_have_policy`). Implemented: `public`, `cluster_internal`, `require_scopes`,
  `require_role`, `require_recent_2fa` (internal JWTs carry `role` and `mfa_at` for dashboard users), and
  identity-service's session policy (`require_session(action, step_up)`).
- Output: JSON only from APIs; HTML only from frontends with React escaping; security headers on all responses
  (`Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin`,
  `Permissions-Policy`, `Cross-Origin-Opener-Policy: same-origin`).
- CSRF for cookie-auth routes (SameSite=Strict + token + Origin check). CORS: dashboard origin only; API keys never
  usable from browsers (secret keys rejected if `Origin` header present).
- Error handling: generic messages, request id, no stack traces; exceptions logged with redaction.
- Concurrency: DB constraints and conditional updates, not application checks alone.

### 3.3 Data
- Encryption at rest: RDS (KMS), S3 SSE-KMS, EBS encrypted; app-level AES-GCM for VPAs, emails, TOTP secrets,
  webhook secrets, raw evidence.
- Encryption in transit: TLS everywhere, including DB (`sslmode=verify-full`) and Redis (TLS + AUTH).
- Keys: per-environment KMS CMKs; automatic rotation; app data keys rotated yearly with re-encryption job.
- PII minimisation (docs/03 §1, §7); logs pass a redaction filter (VPA, phone, email, tokens, keys patterns) with
  tests.
- Backups encrypted, cross-region copy (Hyderabad), restore tested monthly.

### 3.4 Secrets
- AWS Secrets Manager + External Secrets Operator → Kubernetes secrets (encrypted with KMS); no secrets in images,
  repos, Helm values or CI logs. gitleaks pre-commit + CI. Rotation runbooks; DB passwords rotated automatically.
- Services refuse to start with missing/default/short secrets.

### 3.5 Identity and access for staff
- AWS IAM Identity Center with hardware-key MFA; no IAM users; no root usage (alarmed).
- Prod access: break-glass only, time-boxed (≤ 1 h), approved by a second person, session recorded.
- kubectl exec into prod pods disabled by policy except break-glass.

### 3.6 Build and deploy
- CI pipeline: lint → tests → SAST (Semgrep, Bandit) → dependency audit → secret scan → build image (distroless,
  non-root, read-only FS) → Trivy scan (fail on high/critical) → SBOM → cosign sign → push to ECR.
- Kyverno admission: only signed images from our ECR, no privileged pods, no host mounts, resource limits required,
  `runAsNonRoot`, seccomp `RuntimeDefault`, drop all capabilities.
- Branch protection: 2 reviews for critical services (1 for others), required checks, signed commits.

### 3.7 Detection and response
- GuardDuty, CloudTrail (org trail, object-locked), VPC flow logs, WAF logs → SIEM (e.g. OpenSearch/Grafana Loki
  with alert rules).
- Security alerts: signature failure spikes, auth failure spikes, payee changes, key creations, admin actions,
  ledger chain mismatch, illegal state transitions, KMS decrypt anomalies, egress to unknown hosts.
- Incident response runbook: severity levels, on-call, **CERT-In report within 6 hours** for reportable incidents,
  merchant notification, DPDP breach notification (when Rules apply), post-mortem within 5 working days.

## 4. Security testing (see docs/10)
SAST every PR; DAST (OWASP ZAP baseline) nightly on staging; schemathesis fuzzing of all APIs; authz matrix tests;
dependency and image scans; quarterly internal pen-test exercise; external VAPT (CERT-In empanelled auditor) before
launch; bug bounty after launch.

## 5. Security checklist per PR (copy into PR template)
- [ ] New input validated and size-limited
- [ ] Route has explicit auth policy; authz test added
- [ ] Tenant filter + RLS covers new queries
- [ ] No secrets/PII in logs, errors, events
- [ ] New outbound call: timeout, retries policy, SSRF guard if URL is user-influenced
- [ ] Threat model row added if new boundary/secret
- [ ] Migrations safe and reversible
