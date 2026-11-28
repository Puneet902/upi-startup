# 15. Compliance as engineering constraints

Facts below were web-checked on 28 Nov 2026 (see `research/FINAL-DirectUPI-solution.md`, Appendix C). This is not
legal advice; gate G2 is a written opinion from a fintech lawyer.

## 1. Launch gates
| Gate | Requirement | Blocks |
|---|---|---|
| **G1** | Written confirmation from PhonePe (and later each bank) that a merchant may use its callback/status APIs with our software, hosted by us | M6 build-out, live mode |
| **G2** | Fintech lawyer's written opinion: hosted model keeps us a technology service provider, not a Payment Aggregator under the RBI (Regulation of Payment Aggregators) Directions, 2025 (read the version updated 11 Nov 2026); also reviews per-payment overage fees | Live mode |
| **G3** | External VAPT by a CERT-In empanelled auditor, all high/critical fixed | Live mode |

## 2. Regulatory facts → product rules
| Rule (source) | Product/engineering constraint |
|---|---|
| A PA collects funds in escrow and settles to merchants (RBI PA Directions 2025) | We never receive/hold/settle funds; no escrow; no VPAs; fees invoiced separately (ADR-0002) |
| P2P collect requests ended 1 Oct 2025 (NPCI circular 29 Jul 2025) | Intent links and QR only; no collect |
| ₹1 lakh default per-transaction; ₹5 lakh only for listed categories (from 15 Sep 2025) | Default max order ₹1 lakh; higher only if merchant's MCC qualifies and bank allows |
| API usage limits from 1 Aug 2025; non-customer-initiated calls restricted 10:00–13:00 & 17:00–21:30 | ≤ 3 lookups per order; sweeps off-peak; per-connection rate limiter |
| Zero MDR on bank-account UPI today; 0.4% on > ₹2,000 proposed then on hold (Oct 2026) | Pricing never depends on MDR; messaging never says "0% forever" |
| RBI TAT circular (2019): failed debit auto-reversal T+1, ₹100/day compensation | Checkout "stuck payment" help text |
| DPDP Rules notified Nov 2025; main obligations from 13 May 2027 | Hosted = data processor: DPA with merchants, consent text on checkout where we process payer data, deletion, breach process, India storage — build now |
| CERT-In directions (2022): report incidents within 6 h, logs 180 days in India | Logging retention + incident runbook |
| Online Gaming Act 2025: real-money gaming banned incl. payments | Banned category; rules + KYC checks |
| Google Play SMS policy; no deriving SMS data via other APIs | Companion reads only payment-app notifications; pre-review with Google |
| GST on our SaaS fees | billing-service issues GST invoices (CA to confirm SAC/rates) |

## 3. Documents needed before live
Terms of Service, Merchant Agreement (we are software; merchant contracts with its own bank/PhonePe), Privacy
Policy, Data Processing Agreement, Acceptable Use Policy (banned list), Security overview for merchants, Incident
notification policy.
