# checkout-web production headers

Serve every response (HTML and assets) from `pay.directupi.in` with exactly these headers. Replace `<api origin>`
with the edge origin (for example `https://api.directupi.in`) and `<frame-ancestors>` with the per-merchant
allowlist (default `'none'`).

```
Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src <api origin>; base-uri 'none'; form-action 'none'; frame-ancestors <frame-ancestors>
Referrer-Policy: no-referrer
X-Content-Type-Options: nosniff
Permissions-Policy: accelerometer=(), camera=(), geolocation=(), gyroscope=(), microphone=(), payment=(), usb=()
Strict-Transport-Security: max-age=63072000; includeSubDomains; preload
```

Notes:
- The build emits no inline scripts or styles (`modulePreload.polyfill` is off, CSS is an external file, no `style=`
  attributes). `img-src data:` is for the server-supplied SVG QR only (validated to `data:image/svg+xml;base64,`).
- `frame-ancestors` is a header-only directive; it cannot be set via `<meta>`.
- Intent links (`upi:`, `phonepe:`, `tez:`, `paytmmp:`) are navigations, not governed by `default-src`.
- `vite dev` sends the same policy, except `style-src` also allows `'unsafe-inline'` (Vite injects `<style>` in dev)
  and `connect-src` is `http://localhost:8003 ws://localhost:5173` (API plus HMR socket). Never ship the dev policy.
- Build with `VITE_API_BASE=<api origin>`; the CSP `connect-src` must match it.
