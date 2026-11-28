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

## 4. Events
Publishes `merchant.created/updated/suspended/reinstated`, `payee.added/verified/activated/removed`,
`adapter.connected/disconnected`. Consumes `risk.kyc.approved/rejected`, `risk.killswitch.engaged/released`,
`user.created` (create merchant shell on sign-up).

## 5. Tests
Cooling-period enforcement, notification on payee change, status gating matrix, logo upload validation (type sniffing,
size, re-encode, strip metadata).
