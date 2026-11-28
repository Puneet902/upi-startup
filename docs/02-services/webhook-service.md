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
