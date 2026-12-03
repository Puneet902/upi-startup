# Frontends

All: TypeScript strict, React 18 + Vite, Tailwind, built to static assets served from S3 + CloudFront (or
Cloudflare), talking only to edge-gateway/BFF routes. No third-party analytics or scripts on checkout. Strict CSP:
`default-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors <per-merchant allowlist or 'none'>;
base-uri 'none'`. Subresource integrity on all assets. Trusted Types where supported.

## checkout-web (payer)
- URL: `pay.directupi.in/c/{session_token}`. Mobile first, < 50 KB JS gzipped, works on slow 3G.
- Shows merchant display name, verified badge (T1+), amount, order reference, countdown, **payee VPA and name**
  so the payer can check the UPI app shows the same name.
- Phone: buttons for PhonePe / GPay / Paytm / "Other UPI app" (generic `upi://pay`). Desktop: QR.
- Live status: polling every 3 s ships in M2 (10 s after 5 consecutive failures; paused while the tab is hidden). SSE (`/v1/checkout/{token}/events`) needs a streaming edge route later.
- Implementation: `web/checkout-web` (React 18 + Vite, no other runtime deps, plain CSS, hand-written payload validator). Production headers: `web/checkout-web/deploy/headers.md`.
- States: waiting, confirming ("we're checking with the bank"), paid (redirect to `return_url` after 3 s),
  expired, needs attention ("your payment is being reviewed; you'll be contacted"), stuck help (UTR claim form +
  "your bank auto-reverses failed debits within T+1").
- "Report this merchant" link. Test mode: big TEST banner + simulator buttons.
- Can be embedded as an iframe only on the merchant's allowlisted domains (`frame-ancestors`).

## dashboard-web (merchant)
- Mode toggle (test/live) with persistent colour banner in test mode.
- Pages: Home (today's paid, attention count), Orders, **Needs Attention** (primary nav, badge), Payees,
  Connections (adapter health), Developers (API keys, webhooks, event log, request log), Team, Billing, Settings,
  Audit log.
- Every sensitive action triggers step-up 2FA modal. Session timeout warnings.
- Accessibility: WCAG 2.1 AA. English first; Hindi/Telugu UI strings later.

## admin-web (internal ops)
- Separate deployment and domain, reachable only via VPN/Zero-Trust (Cloudflare Access) + SSO + hardware keys.
- KYC review, abuse cases, kill switch, merchant lookup (PII masked by default; reveal logged), incident tools.
- Maker-checker for kill switch release, cap overrides, KYC tier upgrades.

## Tests
Component tests (Vitest + Testing Library), Playwright E2E for checkout and dashboard critical paths, visual
regression for checkout, axe accessibility checks, CSP violation monitoring (report-uri).
