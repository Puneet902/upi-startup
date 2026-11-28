# 16. Business model and pricing

## 1. Principles
- We sell **software**: confirmation, matching, reconciliation, dashboard, webhooks, support.
- **Never a percentage of payment value. Never deducted from the money.** Fees are invoiced separately each month.
- Test mode is free forever. Only **live paid orders** count as usage.
- A per-payment overage is a flat count-based fee (not value-based). Gate G2 lawyer reviews this.

## 2. Plans (hosted by us)
| Plan | Monthly | Included live paid orders | Overage per paid order | For |
|---|---|---|---|---|
| Pay as you go | ₹0 | 0 | ₹1.50 | Tiny merchants, trying live |
| Starter | ₹299 | 300 | ₹1.00 | Small coaching centre / shop |
| Growth | ₹799 | 1,500 | ₹0.75 | Growing business |
| Business | ₹2,499 | 6,000 | ₹0.50 | High volume, multiple staff |
| Enterprise | Custom | Custom | Negotiated | SLA, SSO, multiple accounts, bank adapters setup |
Prices exclude 18% GST. Annual billing: 2 months free.

Add-ons (Phase 2+): WhatsApp alerts (pass-through ~₹0.115/message + 20%), GST invoice generation, dues reminders,
Tally/Zoho sync, bank-adapter onboarding service (₹4,999 one-time), managed self-host (₹14,999 setup + ₹1,499/month).

## 3. Example savings (for sales; assumptions)
Coaching centre, 800 payments/month averaging ₹1,000 (₹8 lakh): gateway at ~2% ≈ ₹16,000 + GST. DirectUPI Growth
₹799. Saving ≈ ₹15,000/month, money lands in their own bank immediately.

## 4. Unit economics (assumptions to validate)
- Infra cost ≈ ₹3–8 per 1,000 paid orders + fixed platform cost (~₹1.5–2.5 lakh/month for prod HA stack in early
  stage [estimate]).
- Target blended ARPU ₹1,000/month; gross margin > 80% at 500+ merchants.
- Base case: 200 paying merchants (~₹25 lakh ARR) at month 12; ~₹3.3 crore ARR at month 36.

## 5. Positioning that survives gateways going 0%
"Money straight into your own bank, confirmed by your bank's/PhonePe's own systems, no settlement wait, no holds, a
small flat price, and the best reconciliation dashboard." Cheaper is a bonus, not the whole pitch.
