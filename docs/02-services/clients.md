# Clients: SDKs and companion app

## sdk-node (TypeScript) and sdk-python
- Thin, typed wrappers over the public API, generated types from the OpenAPI spec plus hand-written ergonomics.
- Features: automatic `Idempotency-Key` generation per call (overridable), retries with backoff on 429/5xx/network
  (idempotent only), timeouts, typed errors, pagination helpers, **webhook signature verification helper**
  (constant-time, tolerance 5 min, supports dual signatures), test-mode simulator helpers.
- No telemetry by default. Zero runtime dependencies beyond the HTTP client.
- Published with provenance (npm provenance / PyPI trusted publishing), signed tags, SemVer, changelog.

```ts
const du = new DirectUPI(process.env.DIRECTUPI_SECRET_KEY);       // du_test_sk_... or du_live_sk_...
const order = await du.orders.create({ amountPaise: 45000, reference: 'INV-1042' });
// redirect payer to order.checkoutUrl
app.post('/webhooks/directupi', raw(), (req, res) => {
  const event = du.webhooks.verify(req.body, req.header('DirectUPI-Signature'), process.env.DIRECTUPI_WEBHOOK_SECRET);
  if (event.type === 'order.paid') fulfil(event.data.reference);
  res.sendStatus(200);
});
```

## companion-android (Phase 2)
- Kotlin, minSdk 26. Pairs with a merchant connection by scanning a dashboard QR (one-time token, 10 min).
- **Build A (Play Store):** `NotificationListenerService` reading only whitelisted payment-app package notifications
  (PhonePe Business, Paytm for Business, GPay for Business, bank apps). Never the SMS app (Play forbids deriving SMS
  data via other APIs). Get Google pre-review before launch. Build B (SMS exception) only if Play grants the
  "UPI and transaction verification" exception.
- Parses on device with signed, version-pinned parser packs. Uploads only: amount, UTR, time, masked payer, package.
- Each event signed with an Android Keystore key (StrongBox when available) over `{device_id, seq, ts, payload_hash}`;
  server checks signature, monotonic `seq`, skew, Play Integrity verdict.
- Offline queue (encrypted Room DB), foreground service with honest battery guidance per OEM, heartbeat every 5 min;
  missed heartbeats → connection degraded alert.
- Trust tier `device_observed`, auto-confirm ≤ ₹2,000.
