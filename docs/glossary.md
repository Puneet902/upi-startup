# Glossary

| Term | Meaning |
|---|---|
| UPI | Unified Payments Interface, India's real-time bank-to-bank payment system run by NPCI |
| NPCI | National Payments Corporation of India |
| VPA / UPI ID | Virtual Payment Address, e.g. `shop@icici`; identifies a bank account on UPI |
| Payee | The merchant's VPA that receives money |
| Intent link | `upi://pay?...` URL that opens a UPI app pre-filled with payee and amount |
| `tr` | Transaction reference field in the intent; we set it to our order reference |
| `tn` | Transaction note shown to the payer |
| UTR / RRN | Unique bank reference number for a UPI transaction (usually 12 digits) |
| P2M / P2P | Person-to-merchant / person-to-person payment |
| Collect request | A pull request asking the payer to approve a debit (P2P collect discontinued Oct 2025; we don't use collect) |
| MDR | Merchant Discount Rate, a fee on merchant payments (zero for bank-account UPI today) |
| PA | Payment Aggregator, RBI-authorised entity that collects and settles funds for merchants |
| TSP | Technology Service Provider: provides software without handling funds (our position) |
| Credit | Money received in the merchant's account, as observed by a confirmation source |
| Confirmation source / adapter | PhonePe merchant API, bank API, companion app, or simulator |
| Trust tier | How much we trust a credit observation: bank_verified, provider_verified, device_observed, simulated |
| Lookup confirmation | Re-checking a callback with the source's status API before trusting it |
| Unique amount | Fallback matching using paise offsets (₹450.07) when a source can't carry `tr` |
| Needs Attention | The review queue for credits/orders that can't be safely auto-matched |
| Livemode | Boolean that separates test-mode data from live-mode data |
| Outbox / inbox | Patterns for reliable event publishing and idempotent consumption |
| RLS | Postgres Row-Level Security |
| Step-up auth | Asking for 2FA again before a sensitive action |
| Maker-checker | One person proposes, a different person approves |
| Kill switch | Per-merchant stop of new orders |
| VAPT | Vulnerability Assessment and Penetration Testing |
| DPDP | Digital Personal Data Protection Act 2023 and Rules 2025 |
| CERT-In | Indian Computer Emergency Response Team |
