# credential-service

## 1. Purpose and boundaries
The **only** component that can read merchant adapter credentials (PhonePe merchant salt/keys, bank API client
certs, OAuth client secrets). Other services ask it to *use* a credential (sign a request, mint a short-lived token,
open an mTLS call through it) and never receive the raw secret.

## 2. API (internal; callers allowlisted by service identity)
| Method | Path | Caller | Notes |
|---|---|---|---|
| POST | `/connections/{id}/credentials` | merchant-service (on behalf of owner with step-up 2FA) | Write-only; returns metadata only |
| POST | `/connections/{id}/rotate` | merchant-service | |
| POST | `/connections/{id}/sign` | verification-service | Body: canonical string to sign; returns signature |
| POST | `/connections/{id}/verify` | verification-service | Verify inbound callback signature with stored salt/key |
| POST | `/connections/{id}/proxy` | verification-service | Performs outbound mTLS call to an allowlisted host/path; returns response |
| DELETE | `/connections/{id}` | merchant-service | Crypto-shred: delete data key |

## 3. Rules
- **Envelope encryption:** each credential has its own data key (AES-256-GCM); data key encrypted with a dedicated
  KMS CMK (`credential-prod`), AAD = `{merchant_id, connection_id, livemode, version}`.
- KMS key policy allows `Decrypt` only to this service's IAM role (IRSA). No human role has decrypt in prod;
  break-glass requires two people and creates a CloudTrail alarm.
- Decrypted material lives only in memory for the duration of the call; zeroed after use where possible.
- `proxy` only to hosts in a static allowlist per adapter (no SSRF): exact host, port 443, path prefix.
- Rate limited per caller and per connection.

## 4. Failure modes
KMS unavailable → fail closed; verification marks connection degraded. Cache of decrypted keys: **none** in MVP.

## 5. Tests
Encryption round-trip with AAD tampering; caller allowlist; SSRF attempts against proxy (IP literals, redirects,
DNS rebinding — redirects disabled, resolved IP must be public and match pinned ranges); crypto-shred.
