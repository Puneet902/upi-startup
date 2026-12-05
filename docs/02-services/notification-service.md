# notification-service

## 1. Purpose
Sends human notifications to merchant staff: email (Amazon SES, ap-south-1), WhatsApp utility templates (Phase 2,
via Meta Cloud API, ~₹0.115/message passed through), optionally SMS for security alerts.

## 2. Notifications
| Trigger | Channel | Recipients |
|---|---|---|
| New attention case (batched every 5 min) | Email, WhatsApp | Finance, owner |
| Payee VPA added/changed, API key created, 2FA changed, new device login | Email (always, cannot be disabled) | All admins + owner |
| Adapter degraded > 5 min | Email | Developers, owner |
| Webhook endpoint failing / disabled | Email | Developers |
| KYC decision, kill switch | Email | Owner |
| Payment received (optional) | WhatsApp | Configured numbers |

## 3. Rules
Templates versioned in repo; variables escaped; no secrets or full VPAs; per-recipient rate limits; unsubscribe
for non-security categories; SPF/DKIM/DMARC (p=reject) on sending domain; bounce/complaint handling.

## 4. Tests
Template rendering/escaping, preference enforcement, security notices non-optional, dedupe of repeated events.

## 5. M3.3 implementation decisions (email only)
- **Recipients** come from identity-service `GET /internal/recipients?merchant_id=&roles=` (own secret
  `DU_NOTIFY_SERVICE_TOKEN`, 3 s timeout): active, email-verified members only. Addresses are never stored here: they
  are fetched at send time and never logged. Directory down: the notification stays queued and retries (1 m, 5 m, 30 m,
  2 h, then every 2 h), giving up with an ERROR log only after 24 h.
- **Pipeline:** event handler -> `notification_intents` (deduped on the source event id) -> per-recipient
  `notifications` (`<dedupe>:<user>` unique) -> SMTP. Jobs run on the durable scheduler; no DB transaction is held
  during SMTP or HTTP. SMTP retries 1 m, 5 m, 30 m, 2 h, then `failed` + ERROR. A crash between SMTP accept and
  recording can send one email twice (at-least-once).
- **Triggers:** `payee.added/activated/removed`, `apikey.created/rolled/revoked`, `security.two_factor.changed` ->
  security, owner + admin, immediate. `match.review_required` -> attention digest, owner + finance, one per
  merchant+mode per 5 min window. `adapter.health.degraded` -> adapter, owner + developer, only if not recovered 5 min
  later. `webhook.endpoint.disabled` (immediate) and `webhook.delivery.failed` (one digest per endpoint per hour) ->
  webhooks, developer + owner. The `webhook.*` payload fields (`endpoint_id`, `reason`) are assumed: read tolerantly.
- **Not built (no event exists yet):** new-device login, KYC decision and kill-switch notices. Payment-received
  WhatsApp is Phase 2. Bounce/complaint handling and SPF/DKIM/DMARC are deployment work (SES), not in this service.
- **Preferences** are per user (JWT `sub`), not per merchant/mode; `security` cannot be disabled (PATCH
  `security:false` -> 400 `invalid_parameter`). Non-security limit: 30 emails/hour/person (`send_log`, no tenant),
  extras `suppressed`; security is never suppressed. Non-security emails carry a signed 30-day unsubscribe link
  (`GET /unsubscribe/{token}`, HMAC `DU_UNSUBSCRIBE_KEY`). Open item (M4): the token (`<b64>.<mac>`, may exceed 64 chars) does not fit the edge `{token}` segment pattern, so there is no public edge route yet; locally `DU_UNSUBSCRIBE_BASE_URL` points straight at notification-api.
- **Emits no events.** Templates are in `app/templates/` (txt + html, autoescape, StrictUndefined); only masked VPAs
  and key-id last4 are shown.
