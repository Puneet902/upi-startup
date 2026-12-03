# merchant-service

## 1. Purpose
Owns the merchant business profile, payee VPAs (where money is received), allowed domains (for `return_url` and
checkout embedding), auto-confirm caps, and adapter **connections** (metadata; secrets go to credential-service).

## 2. API
| Method | Path | Notes |
|---|---|---|
| GET/PATCH | `/merchant` | Display name, legal name, category (MCC), GSTIN, support contact, logo (validated image, re-encoded) |
| POST | `/payees` | Add payee VPA; step-up 2FA; starts verification |
| POST | `/payees/{id}/verify` | Verification by ₹1 test payment from owner to the VPA observed via a connected adapter, plus name check where the adapter provides payee name |
| POST | `/payees/{id}/activate` | **24-hour cooling period** after add/change before it can receive live orders; owner + email notice to all admins |
| GET/POST/DELETE | `/connections` | Connect PhonePe/bank: metadata here, secrets forwarded once to credential-service |
| GET/PATCH | `/settings` | Auto-confirm cap (≤ platform max), device cap (≤ ₹2,000), order expiry default, allowed domains |

## 3. Rules
- A live order can only use an **active, verified** payee VPA. Changing the default payee: step-up 2FA, 24 h
  cooling, notifications to all admins and email on file, audit entry. (Protects against account takeover
  redirecting money.)
- Category must not be on the banned list (risk-service decides; merchant-service enforces `status`).
- Merchant `status`: `pending_kyc`, `active`, `restricted`, `suspended`, `closed`. Only `active` can create live
  orders.

## 3a. Implementation decisions (M2.1)
- **Sign-up shell.** `user.created` (owner) creates the profile (`pending_kyc`), settings for both modes and an
  **active test payee** `test.<merchant id>@simulator`, so test orders work immediately (docs/14 §1). `simulator`
  is not a real PSP handle, so a test QR can never be paid for real; merchants cannot add `@simulator` VPAs.
- **Payee lifecycle:** `pending_verification` → `verified` → `active` → `retired` (replaced) / `removed`. At most one
  `active` payee per merchant+mode (partial unique index); activating one retires the previous one. Test mode:
  verified on add, no cooling. Live mode: `verify` fails closed with `adapter_not_connected` until adapters exist
  (M6); activation needs `verified` and `now ≥ added + 24 h` (`payee_cooling_period`).
- **Who:** read routes any role; `PATCH /merchant`, `/settings` owner/admin; add/verify/remove payee owner/admin with
  2FA in the last 10 min; **activate payee: owner only** with recent 2FA. Callers are dashboard users through the
  BFF (internal JWT, M4).
- **VPAs:** stored AES-GCM encrypted (AAD `payee.vpa:<id>`), plus `vpa_hash` (HMAC key shared with
  verification-service) and masked form. `payee.activated` carries the VPA encrypted under a second key shared only
  with order-service, which needs it for the intent URL. Events never contain a clear VPA.
- **Profile events are published once per mode** (`merchant.created/updated` with livemode false and true) so no
  consumer ever reads across modes. `merchant.settings.updated` carries the full per-mode snapshot with `version`.
- `allowed_domains` is a column of `settings` (≤ 20 hostnames, normalised) rather than a table. `matching_mode` is set
  from the connected source's capabilities (M6), not by the API. Logo upload and `/connections` arrive with M4/M6.

## 4. Events
Publishes `merchant.created/updated/suspended/reinstated`, `merchant.settings.updated`, `payee.added/verified/activated/removed`,
`adapter.connected/disconnected`. Consumes `risk.kyc.approved/rejected`, `risk.killswitch.engaged/released`,
`user.created` (create merchant shell on sign-up).

## 5. Tests
Cooling-period enforcement, notification on payee change, status gating matrix, logo upload validation (type sniffing,
size, re-encode, strip metadata).
