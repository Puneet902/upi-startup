# webhook-service

## 1. Purpose
Delivers merchant-facing events to merchant HTTPS endpoints reliably and verifiably.

## 2. API
`GET/POST/PATCH/DELETE /webhook-endpoints` (step-up 2FA to add/change), `GET /deliveries`, `POST /deliveries/{id}/replay`,
`POST /webhook-endpoints/{id}/test`, `POST /webhook-endpoints/{id}/roll-secret`.

## 3. Rules
- Endpoint URL: https only, public hostname, port 443 or 8443; resolved IPs must be public (block RFC1918,
  loopback, link-local, metadata 169.254.169.254, IPv6 ULA); re-resolve and re-check at every delivery; no redirects
  followed. Per-endpoint event type subscriptions; separate endpoints per mode.
- **Signature header:** `DirectUPI-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, t + "." + raw_body)>`; secret
  `whsec_…` 32 bytes, shown once; rolling keeps old secret valid for up to 24 h (both signatures sent).
- Payload: the event envelope (`id`, `type`, `created`, `livemode`, `data`), no secrets, masked payer VPA.
- **Delivery:** POST, 10 s timeout, success = 2xx. Retry schedule with jitter: 1 m, 5 m, 30 m, 2 h, 6 h, 12 h, 24 h
  (≈ 2 days total), then DLQ state `failed` + merchant alert. Per-endpoint concurrency 5; ordering not guaranteed
  (documented: merchants must use event `created` and fetch latest order state).
- Auto-disable endpoint after 3 consecutive days of failures, with notice.

## 4. Tests
Signature vectors (shared with SDK tests), SSRF suite, retry timing, replay, secret rolling dual-signing,
slow-endpoint isolation (one slow merchant cannot starve others: per-endpoint queues).

## 5. Implementation notes (M3.1)
- **IDs:** endpoints `we_`, deliveries `whd_`. Public event id = the source internal event id (`evt_`).
- **Scopes:** `webhooks:read`, `webhooks:write` (endpoints, deliveries, replay, test, roll), `events:read`
  (`GET /events`, `GET /events/{id}`; 30-day window, newest first, cursor pagination). Cross-tenant or
  cross-mode access returns 404 `resource_missing`. Max 16 endpoints per merchant and mode (currently reported as
  `invalid_parameter`; a dedicated conflict code is requested).
- **Public events:** built by an allow-list translator, never by copying the internal payload. Consumed:
  `order.paid|expired|cancelled|needs_attention|late_payment`, `match.review_resolved`,
  `adapter.health.degraded|recovered`. Stored per merchant and mode, purged after 30 days.
- **Delivery engine:** a no-RLS `delivery_queue` routing table is claimed with `FOR UPDATE SKIP LOCKED` and a lease;
  tenant-scoped transactions wrap, but never span, the HTTP call. Global cap 50, per-endpoint cap 5 (per process).
  Retries 1 m/5 m/30 m/2 h/6 h/12 h/24 h with injectable ±10 % jitter; 8 attempts then `failed` and
  `webhook.delivery.failed`; 3 days of failures disable the endpoint (`webhook.endpoint.disabled`).
- **SSRF:** https only, no userinfo/IP literals, ports 443/8443, every resolved address must be global; the checked IP is
  connected to with the real Host header and TLS SNI; no redirects; 64 KB response cap; no keep-alive.
  `WEBHOOK_ALLOW_PRIVATE_HOSTS` (exact hostnames, http and any port allowed) is accepted only when the environment
  is `local` or `test`.
- **Test event:** `POST .../test` queues a single-attempt `webhook.test` delivery; it is not listed in `/events`.
- **Secret rolling:** the old secret stays valid for 24 h and both `v1=` signatures are sent.
- **Signature vectors:** `contracts/webhooks/signature-vectors.json` (secrets in it are public test constants).
