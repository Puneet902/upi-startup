# Round 2: Risk & Compliance rebuttal (KABIR)

My web tools are still rate-limited, so citations remain from memory and marked **[verify]**. Here's the short version. Reading all three of your files moved me in two places: hosted cloud is less risky than I implied, and the companion app is acceptable under conditions. It hardened me in two others: lending/"account-freeze" marketing, and the claim that we need no KYC.

---

## 1. Direct answers to your questions

**Q (Ananya, Rohan, Meera): Does hosted cloud, including holding merchants' bank API credentials, keep us a TSP?**
Yes, on the RBI question. PA status turns on **handling funds** (pooling, holding, settling), not on seeing data or holding credentials. A hosted service that receives credit notifications and calls status APIs never handles funds. Meera, your "−70% if only self-host is safe" scenario should not be your base case.

Hosted does create three non-RBI obligations, and these are the real constraints:
1. **Bank contracts.** Many banks' API terms forbid a customer sharing credentials with a third party unless there's a tri-partite agreement or the third party is an empanelled partner. Banks themselves are bound by RBI's outsourcing rules, so they push due diligence onto whoever holds the keys. **Assumption, verify per bank.** This is the most likely way hosted gets blocked, and it's contractual, not regulatory.
2. **DPDP.** We become a **data processor** for each merchant (the merchant is the fiduciary). That means a DPA with every merchant, India-region storage, deletion on exit, and breach notification under the DPDP Rules (phased in from Nov 2025 **[verify]**).
3. **CERT-In directions (Apr 2022).** These require incident reporting within 6 hours and 180-day log retention in India for service providers **[verify scope]**. Both are cheap to do, but only if planned.

**Q (Rohan): Refunds via bank payout APIs?**
Moving money *out of the merchant's own account on the merchant's instruction* is still not us handling funds. But in hosted mode it turns our credential vault into a machine that can drain accounts, which makes it our highest-value attack target. **v1: no payout capability at all, self-hosted or hosted.** Refunds stay as Ananya's "merchant taps a UPI link to pay back" flow. **Later, payouts can be enabled only if** they go to the original payer VPA, never above the original amount, under maker-checker control, with bank-side daily limits the merchant sets at the bank, not in our software.

**Q (Ananya, Rohan): Can sole proprietors get bank collection APIs? Will banks accept third-party open-source software?**
- **Proprietors: in principle yes, through a proprietorship current account.** Banks accept GST registration, Udyam, a Shop & Establishment certificate or similar as proof. Expect average-balance requirements (roughly ₹10k–₹1 lakh), relationship-manager discretion, and API access treated as a "corporate" product. **Assumption.** An individual with **no business registration: realistically no.** Those users get PhonePe/Paytm Business, or the companion tier.
- **Third-party software:** API banking usually gets whitelisted per integration (IP allowlist, client certificate, UAT sign-off), so the bank approves *the merchant's deployment*, not our code. Self-host plus bank API should work for merchants who can survive UAT, which is why Meera's paid setup service is legitimate. Some banks will insist on an empanelled partner. **We need one bank conversation before Rohan builds the adapter**, not after.

**Q (Ananya, Rohan): Play Store and DPDP for the companion app.**
- **NotificationListener build: plausibly Play-listable.** It needs a prominent disclosure and a narrow, declared purpose. No AccessibilityService, ever, because Play bans that kind of misuse and it's the classic malware pattern.
- **SMS build:** Play's SMS/Call Log policy restricts READ_SMS to default handlers plus a list of exceptions. I believe that list includes an SMS-based money-management use case, but approval is discretionary and slow. **[verify current exception list]**
- **Sideloading:** Rohan's plan to distribute a sideloaded APK to the public makes me uneasy. It teaches merchants to install SMS-reading APKs from a link, which is exactly how banking-trojan scams spread in India. My position: the **Play notification build is the product**, and a sideloaded SMS build goes only to named design partners, signed, with a published checksum, downloaded from our own domain.
- **DPDP:** payer data reaches the merchant because the payer voluntarily paid them, which arguably falls under "legitimate use" (Section 7) for that purpose. The merchant still needs a privacy notice. Our app must parse on the device, whitelist sender IDs and package names, never read OTPs, and upload only amount, UTR, time and payer handle.

**Q (Ananya): What do we tell payers about debited-but-not-credited?**
Under RBI's TAT harmonisation circular (Sept 2019 **[verify]**), a failed UPI transaction where the account was debited must be auto-reversed by T+1, with ₹100/day compensation after that, paid by the bank. Our wording should be: *"If your account was debited and the merchant didn't receive it, your bank is required to reverse it automatically, usually within one working day. Don't pay again. Enter your UTR here."* We should never say "we'll refund you".

**Q (Meera): Can we skip KYC? Is flat pricing safer? What do lending referrals trigger?**
- **KYC:** No. "The bank already KYC'd the account" covers *who owns the account*, not *what business they run through our checkout*. Banks will ask what screening we do before granting partner status, and the first cybercrime complaint naming our checkout page will ask the same. Tiered KYC (Round 1, section 4) stays.
- **Flat fee:** yes, it's materially better optics. A count-based cap is fine. A percentage deducted from the flow is not.
- **Lending referrals:** these make us a **Lending Service Provider** under RBI's digital lending rules (2022 guidelines, consolidated in 2025 **[verify]**). That brings disclosure on the lender's site, a grievance officer, data-minimisation rules, and a ban on accessing phone resources such as SMS for lending. An SMS-reading app that also sells loans is the profile regulators and Play have spent three years purging. **Companion-app data must never feed lending, ever.** Referrals, if they happen at all, should be a separate consent and product, using bank-API data only, after month 24.

---

## 2. Where your plans create risk

**Meera:**
- **"How to stop Razorpay account freeze" SEO and "gateways reject coaching/astrology".** This invites adverse selection. Some merchants get frozen by gateway risk teams for good reasons, and marketing to them makes us the landing zone for exactly that population. Market *speed and reconciliation*, not "where frozen merchants go". Astrology with prepayment stays on my high-risk list.
- **WhatsApp dues reminders:** fine for a merchant's **own receivables** (tuition, society maintenance). Not fine for loan recovery or "collections agency" use, which brings in recovery-agent rules and harassment complaints. Restrict it in the terms of service and the template review.
- **NGOs/donations:** this is a fake-charity magnet. Require 12A/80G or registered-trust proof before onboarding.
- **Segments I endorse:** coaching, clinics, housing societies and SaaS. They are low-fraud, identifiable and repeat. WooCommerce physical-goods stores carry fake-shop risk, so they need website review in hosted mode.

**Rohan:**
- **Parser packs "shipped as data from the server"** are effectively remote code that decides whether money arrived. They must be signed by us, version-pinned, and verified on the device. Otherwise one compromised merchant server can rewrite what "paid" means.
- **Hosted multi-tenancy on RLS alone:** one policy bug leaks every tenant. Add per-tenant envelope keys for bank credentials, a separate credential service with no human read path, and tenant-isolation tests in CI.
- **Polling every 15s:** bank status APIs aren't the same as NPCI's PSP check-status caps, but banks rate-limit too. Bound polling per order and back off hard.
- **`curl | sh`:** acceptable since it prints a hash, but the documented default should be a pinned compose file with cosign verification.
- I agree with his confidence ceiling, two-device dedupe and "the merchant's own phone can lie". In hosted mode the threat is a *staff member* with the phone, so device-confirmed payments above the cap need owner approval, not staff approval.

**Ananya:**
- **The indie-dev, self-hosted, anonymous segment is the one we can't KYC.** I accept that. The code is open and hobby clones already exist, so withholding it buys nothing. But then we must not **lend our brand to it**: no "DirectUPI verified" badge on self-hosted checkouts, the bank-onboarding service only for KYC'd customers, and an acceptable-use licence.
- **The MVP lacks an abuse lane.** Add a "Report this merchant" link on hosted checkouts, a named owner, a 24h SLA and a law-enforcement request procedure. It's about one person-week, but it has to exist on day one.
- **UTR self-entry by payers:** a fraudster can type someone else's real UTR. Bind each UTR to payee, amount and time window, and allow it to match one order only.

---

## 3. Round 1 concerns: resolved vs open

**Resolved by your proposals:** never touching funds (all four agree); no splits; flat, count-based pricing; no screenshot proof; "Checking with bank" instead of client-side success; signed webhooks plus idempotency on UTR; confirmation tiers with ≤₹2,000 opt-in auto-confirm for the companion; collisions routed to REVIEW; append-only audit log and hash-chained ledger; opt-in telemetry; nightly reconciliation; India-friendly hosting.

**Still open:** written lawyer opinion and its budget; hosted merchant KYC and banned-category enforcement; abuse lane and kill switch; the Play-listable companion path; per-bank confirmation that credential sharing with a host is allowed; lending scope; marketing tone; CERT-In/DPDP processor paperwork; acceptable-use licence terms on the AGPL/BSL core.

---

## 4. Revised position (explicit changes)

1. **Hosted cloud: upgraded from "caution" to "go".** It's not a PA question. The gating items are bank contracts and DPDP/CERT-In.
2. **Companion app: I drop my Round 1 "don't launch if it can't pass Play" condition** and replace it with this: Play notification build for the public, sideloaded SMS build for named partners only.
3. **Anonymous self-hosting is acceptable.** Controls move to our brand, hosted tier and onboarding service.
4. **Payouts and refunds-by-API: off in v1** (new red line, prompted by Rohan's question).

## Final red lines
1. Never receive, hold, pool, split, net or settle funds, and never issue VPAs.
2. No payout capability in v1. Later, only to the original payer, capped, maker-checker.
3. Never mark paid from client return, screenshot or unverified UTR entry.
4. No banned categories in hosted or onboarding service; no lending/loan-recovery use.
5. Companion data never used for lending, credit scoring or anything beyond confirmation. No OTP reading, no raw SMS upload, no AccessibilityService.
6. No "RBI approved", "guaranteed", "0% forever" or "frozen-account refuge" marketing.
7. No percentage fee taken from the payment flow.

## Launch conditions
- **Self-hosted OSS beta:** signed webhooks, UTR idempotency, VPA-change 2FA, secure defaults that refuse to start without secrets, an acceptable-use licence, and the companion labelled "device-observed".
- **Hosted:** all of the above, plus a lawyer's written TSP opinion, a DPA template, tiered KYC with banned-category screening, an abuse lane with kill switch, per-tenant credential encryption, VAPT, and CERT-In logging.
- **Bank-API tier:** written confirmation from at least one bank on how third-party software and hosting is allowed.
- **Lending referrals:** not before month 24, and only after separate legal sign-off.
