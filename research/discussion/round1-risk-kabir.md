# Round 1: Risk & Compliance opening position (KABIR)

**Role:** Fintech Risk & Compliance Lead, the constructive skeptic.
**Bottom line up front:** DirectUPI can be built legally as a **technology service provider (TSP) that never touches money**. That status is fragile, though. We lose it the moment we route, hold, pool, split or "guarantee" funds, or start behaving like the party that onboards merchants for a bank. The bigger near-term danger is **fraud and abuse, not licensing**. A zero-fee, low-KYC, self-hostable UPI collection kit is exactly what scam shops, betting operators, illegal lenders and mule networks are looking for. If we don't design against that from day one, banks will freeze our merchants' accounts and our name will turn up in cybercrime FIRs.

> **Research note:** my web search and fetch tools hit a usage limit during this round, so I could not re-open the circulars. Every citation below comes from memory and is marked **[verify URL/date]**. Before anything goes to a lawyer or investor, someone has to re-check them against rbi.org.in and npci.org.in. I've kept "fairly sure" and "verify with a lawyer" separate throughout.

---

## 1. Regulatory map

### 1a. RBI Payment Aggregator / Payment Gateway rules

**Fairly sure:**
- The base framework is RBI's *Guidelines on Regulation of Payment Aggregators and Payment Gateways* (17 Mar 2020, DPSS.CO.PD.No.1810/02.14.008/2019-20), plus a clarification in Mar 2021. **[verify: rbi.org.in/Scripts/NotificationUser.aspx?Id=11822]**
- These guidelines define a **PA** as an entity that facilitates e-commerce merchants accepting payments by **pooling funds from customers and settling them to merchants**. PAs need RBI authorisation under the PSS Act 2007: ₹15 cr net worth at application, ₹25 cr by the end of year 3, an escrow account at a scheduled bank, merchant KYC/due-diligence duties and PMLA reporting.
- A **PG** is defined as an entity that provides **technology infrastructure** to route and process payments **without any involvement in handling funds**. PGs are not licensed; RBI only "recommends" baseline security practices for them.
- Later categories: **PA-CB** (cross-border, Oct 2023 circular) and **PA-P** (physical/offline PoS, draft Apr 2024). My recollection is that RBI consolidated online, offline and cross-border PAs into **Master Directions on Regulation of Payment Aggregators in Sept 2025**. **[verify exact title/date on rbi.org.in]** PA-CB doesn't apply to us. PA-P matters only if we ever handle in-store QR settlement, which we must not do.

**Where a tech provider crosses the line into being a PA (my working test):**

| We stay a TSP/PG if... | We become a de facto PA if... |
|---|---|
| Money goes payer bank to the merchant's own account, through the merchant's own VPA | Money lands in any account or VPA we control, even "temporarily" |
| The merchant has a direct contract with its bank | We sign the bank contract and then sub-onboard merchants under us |
| We only read status from the merchant's bank or device | We settle, split, net off fees or run refunds out of a pool |
| Our fee is a SaaS subscription, invoiced separately | Our fee is deducted from the payment flow, or charged per transaction as an MDR substitute |
| Our copy says "software" and "confirmation" | Our copy says "gateway", "guaranteed settlement" or "we collect for you" |

**Verify with a lawyer:**
- Does a **marketplace split** (one checkout, several merchants) push us over the line even if each leg goes direct? My view: don't build splits in the MVP.
- Does a percentage fee look like MDR in substance? I'd keep pricing flat, as Meera's plans already propose.
- Does our onboarding/KYC (section 4) make us an "agent" of the merchant's bank? That's also outsourcing, see section 5.

### 1b. NPCI UPI rules

**Fairly sure:**
- **P2P collect (pull) requests were discontinued from 1 Oct 2025.** **[verify NPCI circular, around July 2025]** P2M collect still exists, but only for bank- or PSP-onboarded merchants. Our design should be **intent link / dynamic QR only**.
- The **standard per-transaction cap is ₹1 lakh**. Some P2M categories (capital markets, insurance, tax, education, hospitals, etc.) have higher caps of up to ₹5 lakh per transaction, raised again in Sept 2025. **[verify]** These higher caps apply only to correctly categorised merchants (MCC). Our SDK should enforce ₹1 lakh by default.
- **API usage limits from 1 Aug 2025:** NPCI capped balance enquiries and **check-transaction-status calls** and asked PSPs to throttle them. **[verify]** This rules out any architecture that hammers status-check APIs on a schedule. Prefer bank webhooks.
- **A merchant VPA must belong to a merchant onboarded by a bank or PSP**, with the correct MCC. A personal VPA receiving commercial volume is classed as a P2P account doing P2M business. Banks flag this and can freeze or limit the account. "Small merchants" can be onboarded on savings accounts with light KYC under NPCI's merchant categories, but within volume limits.
- A plain `upi://pay` link to a personal VPA with a `tr` reference isn't bank-verified. Some UPI apps now show warnings, or block high-value payments to unverified payees.

### 1c. MDR

- The zero MDR on bank-account UPI P2M (Section 10A of the Payment and Settlement Systems Act / Income Tax Act Section 269SU regime, from Jan 2020) is **fairly sure**.
- Proposals for MDR on large merchants have kept surfacing through 2025–26. The brief's 0.4% (₹2,000+, capped at ₹300, from 15 Oct 2026) claim is **unverified**, and I couldn't re-check it this round. **Business impact:** if MDR returns, the merchant's bank deducts it on direct payments too. Our pitch then has to be "no gateway platform fee", not "zero cost". Meera's messaging must not promise "0% forever".

### 1d. DPDP Act 2023 and the Rules

- **Fairly sure:** the DPDP Rules were notified in Nov 2025 with phased commencement; most obligations bite around 12–18 months later, so mid-2027. **[verify MeitY notification]** Penalties go up to ₹250 cr per breach category.
- The SMS-reader companion app processes **personal data of third parties** (payer names, VPAs, bank details, OTP-adjacent messages). In hosted mode we are a **data processor** for the merchant (the merchant is the fiduciary). In self-hosted mode the merchant carries most of the obligation, but we still ship the code that collects it.
- Controls: read only messages from a whitelist of bank sender IDs, parse them on the device, send only amount, reference, UTR and timestamp to the server, never send raw SMS, never read OTPs, and get explicit consent with a purpose statement.
- **Google Play policy** is a harder constraint than DPDP. READ_SMS is restricted to default SMS apps and approved exceptions, and NotificationListener use is scrutinised. A Play rejection would kill the SMS path. **Ask Rohan:** sideloaded APK? That carries its own trust problems.

### 1e. GST, tax and KYC

- **Fairly sure:** our SaaS fees attract 18% GST. If we only invoice for software, we are **not** an e-commerce operator collecting on the merchant's behalf, so no Section 52 TCS. That changes the moment we collect anything for the merchant. Merchants above the GST threshold need a GSTIN; our GST invoice add-on must not imply we are the supplier.
- **KYC:** no statutory KYC duty applies to a TSP (we aren't a PMLA reporting entity). Banks will contractually push their KYC expectations onto us, though, and our own abuse risk demands it (section 4).

---

## 2. Hosted cloud vs pure self-hosted

Self-hosting is the cleaner legal story. We ship software, the merchant runs it, the merchant's bank holds the relationship. **The hosted version does not make us a PA by itself**, as long as money never routes through us. It does change four things:

1. **We become a data processor** holding payer data at scale. That brings DPDP processor duties, breach notification, and data localisation in India (RBI's 2018 payment-data storage direction applies to PSOs, but banks will impose it on us anyway).
2. **We become an outsourcing vendor to banks** if we hold bank API credentials on the merchant's behalf. Expect infosec questionnaires, VAPT and possibly ISO 27001 / SOC 2 asks.
3. **We become the obvious target** for subpoenas and police notices, and for merchants who scam through us.
4. **We become a single point of compromise.** One breach of the hosted callback service lets an attacker forge "paid" events for every merchant.

**Design rules so we never touch funds (non-negotiable):**
- The VPA in every QR or link is the **merchant's own bank-issued merchant VPA**. Our system cannot overwrite it except through a signed merchant configuration change with 2FA and a 24h cooling-off notice.
- No company bank account is ever used for customer payments. No "wallet", "balance", "payout", "settlement" or "refund from DirectUPI" features exist.
- Refunds are initiated **by the merchant from their own bank**. We only record the refund.
- Our subscription is billed separately (through Razorpay, ironically) and never netted.
- Hosted infrastructure runs in Indian regions, and bank credentials sit in a KMS/HSM-backed vault, scoped per merchant.

---

## 3. Scam and fraud threat model

L = likelihood, I = impact (High/Medium/Low).

| # | Threat | L | I | Control |
|---|---|---|---|---|
| 1 | **Fake payment screenshots** | H | H | Never accept screenshots as proof. Only bank webhook, PSP API or verified-SMS matching marks an order paid. The UI says "Awaiting bank confirmation", never "Paid", on client return. |
| 2 | **Spoofed or forwarded SMS** ("credited ₹450.07" typed by the fraudster, or sent from a lookalike sender) | H | H | Accept only DLT-registered bank sender headers (e.g. `XX-HDFCBK`) on the device. Require a UTR, cross-check the account last-4 digits, mark SMS-confirmed payments with a lower **"device-confirmed" trust level** and cap them (e.g. auto-fulfil only up to ₹2,000; hold anything above for manual check). |
| 3 | **Notification injection** (malicious app posts a fake GPay/bank notification; rooted device) | M | H | Filter on package name, use Play Integrity/attestation, detect root, and require SMS plus notification agreement for higher amounts. |
| 4 | **Replayed or forged callbacks** to the merchant's order endpoint | H | H | HMAC-signed callbacks with timestamp and nonce, 5-min window, idempotency on UTR and order ID, mTLS for bank webhooks, IP allowlists. A UTR can mark exactly one order paid, once. |
| 5 | **Amount collisions** (two open orders at ₹450.07; a payer pays ₹450 instead of ₹450.07) | H | M | Unique-paise reservation per merchant with expiry, a short validity window (10–15 min), no fuzzy matching, and unmatched credits go to a manual reconciliation queue. At volume, paise uniqueness runs out (only 99 slots per rupee value), so this path suits low-volume merchants only. |
| 6 | **Merchants running scams** (fake shops, fake investment, task scams) | H | **Critical** | Onboarding KYC, banned categories, chargeback/complaint monitoring, a public "report this merchant" link on every checkout page, a kill switch in hosted mode, and a licence term in the self-hosted SDK that bars prohibited use. |
| 7 | **Betting/real-money gaming** (banned under the Online Gaming Act 2025 **[verify]**), illegal forex, crypto P2P | H | Critical | Banned category, keyword and domain screening, and an immediate kill. Never take these merchants for "growth". |
| 8 | **Illegal digital lending** (loan apps collecting EMIs into random VPAs) | M | Critical | RBI digital lending rules require repayments to go directly to the regulated entity's account **[verify 2022 guidelines / 2025 Directions]**. We refuse lending/collections use unless the merchant is an RBI-regulated NBFC/bank, verified through the RBI regulated-entity list. This also limits Meera's "dues reminders/collections" add-on. |
| 9 | **Money mule accounts** (merchant VPA is a rented account; volume spikes; many small payers) | M | H | Velocity rules, payer/merchant name mismatch checks, alerts on sudden GMV jumps, and no instant onboarding at high limits. |
| 10 | **QR swap at the payer side** (sticker over a shop QR; tampered checkout page) | M | M | Dynamic, signed QRs only. Show payee name and amount in our UI, and tell the payer to match the payee name shown in their UPI app. CSP and SRI on hosted checkout. |
| 11 | **Fake QR / phishing pages impersonating merchants** | M | M | Branded, verified hosted checkout domain, and DMARC on our email. |
| 12 | **Refund fraud** (claims "not received" after a real payment; social engineering of merchant staff) | M | M | Refunds only against a matched UTR, never to a different VPA than the payer's, with role-based approval and audit logs. |
| 13 | **Insider/merchant-staff misuse** (staff swap the VPA to their own) | M | H | VPA change requires owner 2FA, gets a 24h hold and emails/SMS the owner. Immutable audit log. |
| 14 | **Our own insider** (hosted ops staff changing configs) | L | Critical | Least privilege, break-glass access only, and no human access to bank credentials. |
| 15 | **Bank account freezes** (police notice on a merchant account because a defrauded payer filed a complaint, even against an honest merchant) | M | H | Educate merchants up front, keep downloadable proof of every transaction (UTR, order, delivery), and offer a "dispute pack" export. We cannot prevent freezes. |
| 16 | **Account/API-key takeover** of a merchant dashboard | M | H | 2FA mandatory, scoped keys, key rotation, anomaly alerts. |

---

## 4. Merchant onboarding & KYC (even if not legally required)

**Tiered approach:**
- **Tier 0, self-hosted OSS (anonymous):** we can't KYC. We mitigate through licence terms (acceptable-use clause), no hosted features, and no bank-API connectors without registration. Bank-API mode effectively forces a KYC'd current account anyway, because the bank has done it.
- **Tier 1, hosted, SMS mode:** PAN (name match via a verification API), mobile OTP, website/app URL review, declared category, a ₹1 lakh/month GMV cap and ₹2,000 auto-fulfil cap.
- **Tier 2, hosted, bank-API mode:** GSTIN or Udyam, current-account proof (the bank's onboarding implies their KYC), director/proprietor PAN, website review (refund policy, contact address, T&Cs), and a beneficial-owner declaration.
- **Ongoing:** monthly risk score, re-review on GMV spikes and complaint thresholds.

**Banned categories:** real-money gaming/betting, crypto/VDA P2P, forex trading/binary options, unregulated lending or "instant loans", chit funds/MLM/ponzi-style "investment plans", adult content, weapons, drugs/pharma without licence, tobacco/vapes (e-cigarettes are banned in India), counterfeit goods, "task/part-time job" schemes, astrology/miracle cures with prepayment, unlicensed escort or dating, donation drives without 12A/80G or registered trust status, and anything on the RBI Alert List of unauthorised forex platforms.

**Risk score inputs:** category, business age, website quality, domain age, GMV vs declared turnover, ticket size spread, share of payers from new VPAs, complaint count, payer-name diversity, and night-time volume.

---

## 5. Bank relationships (mostly assumptions; verify by actually calling banks)

- **How access works:** banks expose UPI collection APIs (create a dynamic QR/VPA, receive a credit callback, check status) to **current-account holders**, through API banking portals: ICICI Developer Portal, HDFC API, Axis Bank API, Yes Bank API Banking, Kotak FYN and similar. **[assumption: product names and availability change; verify]**
- **Two models:**
  1. **Merchant-direct:** each merchant signs with its bank and plugs its keys into our software. We're just the integration. This is slower per merchant but legally cleanest.
  2. **TSP/partner empanelment:** we sign a technology partner agreement and the bank lets us onboard its account holders faster. This comes with the RBI outsourcing framework for banks/PSOs (2021), infosec audit, VAPT, a bank-side risk committee, and possibly escrow of source code.
- **Realistic timelines (assumption):** merchant-direct, 3–8 weeks per merchant (account opening plus API activation plus UAT). TSP empanelment, 3–9 months, often longer for an unknown startup.
- **Likelier partners for a small startup (assumption):** Yes Bank, IDFC First, RBL, IndusInd, AU Small Finance Bank, Equitas, and some cooperative/payments-oriented banks are historically more fintech-friendly. ICICI and HDFC have the best APIs but slower partner processes. Start with **one bank** and do it properly.
- **PhonePe Business / Paytm for Business APIs** are the pragmatic bridge. Note that these are themselves licensed PAs or TPAPs, so using them is fine for us. It just means we're not "gateway-free" in that mode.

---

## 6. Red lines and "don't launch" conditions

**Red lines (never):**
1. Never receive, hold, pool, split, net or settle customer funds, even for a minute, even for refunds.
2. Never issue VPAs to merchants ourselves or put payments through our own VPA.
3. Never mark a payment "paid" on client-side success or a screenshot.
4. Never onboard banned categories, and never bend this for a big logo.
5. Never upload raw SMS or read OTPs; never store payer data outside India in hosted mode.
6. Never market as "payment gateway licensed", "RBI approved", "guaranteed settlement" or "0% forever".
7. Never charge a percentage fee taken out of the payment flow.

**Don't launch if:**
- No written opinion from a fintech lawyer confirms TSP status for both self-hosted and hosted designs.
- The SMS path can't pass Play policy, and we'd be shipping a sideloaded SMS-reading APK to the public.
- The hosted version lacks callback signing, idempotency on UTR, 2FA on VPA changes, and a kill switch.
- We have no abuse-handling process: a named person, a 24h SLA on reports, and a law-enforcement request procedure.
- The only confirmation method at launch is SMS and we're pitching it to merchants as "reliable". If we launch SMS-only, it has to be labelled beta/low-value.

---

## 7. Questions and challenges

**ANANYA (Product):**
- Is the MVP bank-API-first (slow, one bank) or SMS-first (fast, fragile, risky)? I'll accept SMS-first only with trust levels and amount caps visible in the UX.
- Who in the target user base can actually open a current account with API access? Many "small sellers" can't. That shapes the ICP.
- Will you accept "Awaiting confirmation" states and manual reconciliation queues in the UX? They're essential, not polish.

**ROHAN (Engineering):**
- How do we make UTR idempotency, signed callbacks and VPA-change 2FA impossible to misconfigure in self-hosted deployments? Secure defaults, refuse to start without a secret.
- How does the companion app get through Google Play's SMS/notification policies? What's plan B?
- How do we stay inside NPCI's status-check API limits? Webhooks first, bounded polling only as a fallback.
- Hosted mode: tenancy isolation, India-region hosting, KMS for bank credentials, audit log immutability.

**MEERA (Growth):**
- "Cheaper than Razorpay" attracts the riskiest merchants first. Which segments are low-fraud (SaaS, coaching, D2C with GST, clinics)? Can we market only to them?
- Collections/dues reminders and NBFC loan referrals walk straight into digital-lending rules. Are you willing to restrict collections to regulated lenders, or drop it?
- If MDR returns for large merchants, does the business still work on "no platform fee" alone?
- Can we budget for a fintech lawyer opinion (rough guess ₹1.5–4 lakh **[assumption]**) and a VAPT before hosted launch?
