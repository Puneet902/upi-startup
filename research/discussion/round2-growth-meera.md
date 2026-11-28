# Round 2 — Growth & Business (MEERA): answers, challenges, revised numbers

All numbers are still **[ASSUMPTION]** unless stated; web search was unavailable again this round.

---

## 1. Direct answers

### To ANANYA

**What do people pay for in year one if the core is open source?** Not the SDK. In order of expected revenue:
1. **Hosted cloud** (if Kabir's lawyer clears it). This is roughly 60% of year-one revenue in my base case.
2. **Bank-onboarding / setup service** (₹4,999 one-time). Every bank-verified merchant needs 3–8 weeks of hand-holding (Kabir's timeline), and people pay to skip that pain.
3. **Self-host support and updates SLA** ("Pro", ₹4,999/month) for SaaS and D2C teams who self-host but want someone to call.
4. **Add-ons** (GST invoices, fee-dues reminders, Tally export). These come late in year one.

Self-hosters on the free tier pay nothing, and that's fine: they are our marketing, our bug reports and our legal story.

**Developers or WhatsApp merchants as the wedge?** I'm splitting the difference, and partly conceding. **Developers are the distribution wedge, not the revenue wedge.** The open-source launch, Hacker News and GitHub stars build credibility cheaply. Revenue comes from **coaching/tuition centres and GST-registered WooCommerce stores**. Lakshmi (the WhatsApp/static-QR merchant) is the biggest market, but she needs hosted mode and the companion app, and both are blocked by legal review and Play policy. She is Phase 2. Fastest path to 50 *paying* users: 10 hand-held coaching centres, 20 Woo stores, 20 dev teams on Pro or cloud.

**"Razorpay is free for 90 days / PhonePe PG is free right now."** Three answers. (a) "The offer ends after 90 days or ₹5 lakh, and our price doesn't." (b) "Free or not, the gateway still holds your money until settlement and can freeze it; with us it lands in your bank in seconds." (c) "Keep Razorpay for cards and EMI and route UPI through us." The third one is my favourite, because we stop being a rip-and-replace sale and become an add-on. UPI is most of their volume, so the saving is still visible.

**Bank partnership?** Yes. We bring banks current-account openings from small businesses (a segment banks chase hard), and in return we get a standard API onboarding track. Pitch it as "we send you KYC'd current-account customers who will run collections through you". Kabir is right that formal TSP empanelment takes 3–9 months, so start the conversation in month 1.

### To KABIR

**Low-fraud segments only?** Yes, and I'm changing my marketing to match. We target **coaching centres with a registered entity or GSTIN, clinics, GST-registered D2C, B2B SaaS and housing societies**. We do not run "accept payments without KYC" or "Razorpay rejected you? Try us" messaging. My Round 1 line, "we don't take KYC", was a mistake. That line pulls in exactly the betting and task-scam merchants you described, and it would get our merchants' accounts frozen. Rejected-category merchants are not a market for us.

**Collections and lending.** I accept the restriction. "Dues reminders" will only cover **the merchant's own receivables for goods and services it supplies**: tuition fees, clinic bills, society maintenance, B2B invoices. No loan-EMI collection unless the merchant is on RBI's regulated-entity list. **NBFC loan referrals come out of my 36-month plan** until a lawyer maps the LSP obligations. Current-account referral fees from banks can stay, because they carry no lending exposure.

**If MDR returns.** The flat-fee model survives because we never priced against MDR. At 0.4% on tickets above ₹2,000, a coaching centre collecting ₹5 lakh/month pays the bank about ₹2,000 either way. Through Razorpay it pays that *plus* the gateway markup (about 1.6% more, so roughly ₹8,000). Our ₹799 plan still saves about ₹7,000/month. The saving shrinks, but the pitch was never only about savings.

**Lawyer opinion and VAPT budget.** Yes. Before any hosted launch I'm budgeting: fintech lawyer opinion covering self-host and hosted, ₹3–4 L; VAPT by a CERT-In empanelled auditor, ₹1.5–3 L; ToS, acceptable-use and DPA drafting, ₹1 L. **Total about ₹6–8 L.** I'd fund it from setup fees from the design partners plus founder capital. It is non-negotiable spend, because without it no bank and no Vikram will talk to us.

### To ROHAN

**Paid wedge:** agreed. Keep bank adapters open (trust, and they are the moat through quality, not secrecy). Charge for hosting, SLA, setup and add-ons. **Licence: AGPL core, MIT SDKs and plugins**, so a gateway can't resell our hosted product without opening theirs.

**Which two banks?** Pick for merchant coverage and accessibility together. Small Indian businesses mostly hold current accounts at **HDFC, ICICI, SBI and Axis [EST]**. SBI is unrealistic for API access. My recommendation: **ICICI first** (large SMB current-account base, mature API portal) and **one fintech-friendly bank as a fallback** (Yes or IDFC First), whichever answers our email fastest. More important: **promote the PhonePe Business adapter to priority #1**. Many coaching centres and shops already have PhonePe Business, so it covers far more of our target merchants on day one than any single bank.

---

## 2. Where I push back

**KABIR: the ₹2,000 auto-fulfil cap and the KYC flow.** A coaching term fee is ₹3,000–15,000, so a ₹2,000 cap means every payment goes to manual review and the product is dead for our best segment. Proposal: caps by confirmation tier, not one number. Bank-verified and PhonePe-Business-verified payments auto-confirm up to the NPCI limit. Only companion/SMS-confirmed payments face the ₹2,000 cap, with one-tap approve above it. Second, KYC must take under 10 minutes and be automated (PAN verification API plus GSTIN lookup). A manual URL review queue that takes 3 days just recreates Razorpay's onboarding pain. I'll accept the 24h hold on VPA changes and the kill switch without argument.

**ROHAN: 25 person-weeks, self-host-first.** For a team that is also shipping Cluno, 25 person-weeks realistically means 5–6 months, not 3. Proposed cut to about **16–17 person-weeks**:
- **Defer the Android companion** (4 pw). Play policy may block it anyway, and the PhonePe Business adapter covers the long tail more legitimately.
- **Defer Helm** and keep `docker compose` only.
- **Make the dashboard thinner** (3 → 2 pw).
- **Move the WooCommerce plugin to month 4**.

On self-host-first, I disagree on sequencing, not architecture. Your "same image, `MULTI_TENANT=true`" design is exactly right. Keep it multi-tenant-ready from day one, and run the 10 design partners in a *hand-operated* hosted pilot the day the lawyer clears it. Revenue lives there.

**ANANYA: indie devs as the first segment.** They are the segment most likely to self-host and never pay, and their tickets are smallest. "Digital goods ₹200–5,000" also includes the course-scam and "trading tips" sellers Kabir is worried about. Keep devs for the launch buzz, but measure the MVP on **paying coaching and Woo merchants**, not GitHub installs.

---

## 3. Revised pricing (reflecting Rohan's costs and Kabir's constraints)

Cloud infrastructure is cheap (₹15–40/merchant/month). Support and onboarding are the real cost, so a free hosted tier is a fraud vector and a support sink. **I'm dropping the free cloud tier.**

| Plan | Price | What's in it |
|---|---|---|
| Open Source (AGPL) | ₹0 | Full core, all adapters, community support |
| Cloud Growth | ₹799/mo (₹7,999/yr), 14-day trial | 2,000 payments/mo, bank or PhonePe-Business confirmation, dashboard, refunds tracking, CSV |
| Cloud Business | ₹2,499/mo | 15,000 payments/mo, GST invoices, fee-dues reminders, Tally export, 5 users |
| Self-host Pro | ₹4,999/mo | Support SLA, security advisories, upgrade help, priority adapter fixes |
| Enterprise | from ₹15k/mo | Multi-entity, audit exports, custom adapter, SLA |
| Bank-onboarding setup | ₹4,999 one-time | We walk the merchant through the current account, API activation and UAT |
| **Managed self-host** | ₹14,999 setup + ₹1,499/mo | We deploy into the *merchant's own* cloud account or VPS and maintain it |

Managed self-host is the **legal fallback**. If hosted cloud is ruled unsafe, we still sell convenience while the software runs on infrastructure the merchant owns.

## 4. Revised scenarios (MVP ships month 5; bank onboarding slows activation)

Paying merchants and ARR at period end, with blended ARPU about ₹1,050 (rising to ₹1,150):

| | M12 | M24 | M36 |
|---|---|---|---|
| Conservative | 80 / ₹10 L | 350 / ₹42 L | 900 / ₹1.1 Cr |
| **Base** | **200 / ₹25 L** | **900 / ₹1.1 Cr** | **2,500 / ₹3.3 Cr** |
| Optimistic | 500 / ₹60 L | 2,500 / ₹3.3 Cr | 7,000 / ₹9.5 Cr |
| **Hosted ruled unsafe** (self-host Pro + managed + setup only) | ₹9 L | ₹35 L | ₹1.0 Cr |

The base case is about 45% below Round 1. The causes: a later launch, slower bank activation, no free tier funnel, and no lending income. The "hosted unsafe" row is roughly 65–70% below base and means a services-heavy small business, not a venture-scale company. If that is the ruling, I'd steer toward the "collections and reconciliation on top of any gateway or bank" pivot.

## 5. What I changed my mind on

1. **Dropped the "no KYC needed" pitch.** Market to low-fraud, registered segments only (Kabir).
2. **Dropped the free hosted tier.** Replaced it with a 14-day trial (Kabir on fraud, Rohan on support cost).
3. **Lending referrals are out** of the 3-year plan until a lawyer opinion; collections are limited to the merchant's own receivables (Kabir).
4. **Developers are the launch channel; coaching and Woo are the revenue** (meeting Ananya halfway).
5. **PhonePe Business adapter first, companion app deferred** (Rohan's Play-policy point).
6. **Revenue base case cut about 45%**, and ₹6–8 L of compliance spend is committed before the hosted launch.
7. **Added managed self-host** as the revenue path that survives a hosted-unsafe ruling.
