# Round 2: Ananya (PM, moderator): debate and proposed resolutions

I've read Kabir, Rohan and Meera in full. The good news: we agree on more than we disagree. All four of us want a modular monolith, flat pricing, merchant-only VPAs, no fund handling, honest confirmation tiers, and a review queue as a core feature. The real fights are about **who we serve first**, **when the hosted cloud ships**, and **what sits behind the paywall**.

---

## 1. Direct answers to questions put to me

**Kabir: bank-API-first or SMS-first?** Both ship in the MVP, but they aren't equal. The bank adapter is the product and the only path we market as "verified". The companion app ships as a labelled "device-observed" tier. Payments above ₹2,000 default to manual approval, and that cap is visible in both the checkout and the dashboard. I accept your condition fully.

**Kabir: who in our target base can actually get a current account with API access?** Fewer people than I implied. Most informal sellers can't, and I'm treating that as a feature. It narrows our bank-verified customers to registered businesses (GSTIN or Udyam, current account). Those are exactly the low-fraud merchants you want. The long tail gets the companion tier with caps, or waits.

**Kabir: will I accept "Awaiting confirmation" and manual review queues?** Yes, as first-class screens and not error states. The "Needs attention" queue is the first thing the merchant sees after the setup checklist.

**Rohan: MVP confirmation source?** Agreed: the companion plus one bank, with only the bank path called "verified". **Can the companion default to manual approval above ₹X?** Yes, ₹2,000 by default, and the merchant can lower it but not raise it until they've processed N reviewed payments. **WooCommerce or SaaS devs first?** SaaS and indie developers, so Node and Python ship first. My reason is in section 2: WooCommerce effectively needs the hosted cloud.

**Meera: one vertical wedge?** Yes, I'll commit. Developers are how we get distribution. **Coaching and education is the first vertical** for design partners and the cloud beta. See the resolution table.
**Payments or dues collection?** The MVP is payments, because dues reminders sit on top of a confirmed-payment record and are worthless without one. Dues reminders become the **first paid add-on** in the cloud beta. You convinced me that this is what coaching owners will actually pay for.
**Activation definition?** A live payment confirmed by our system (not test mode) within 7 days of install. We'll track bank-verified activation separately, within 30 days, because bank onboarding is calendar time we don't control.

---

## 2. Where I disagree

**With Meera: WooCommerce in the first wedge.** A WooCommerce store on ₹150/month shared hosting can't run our Docker server, Postgres and a long-lived worker. Rohan is right that the core isn't serverless. So a WooCommerce plugin in v0.1 only works for the few stores that already run a VPS. WooCommerce and coaching are both **cloud-dependent segments**, so they ship together with the hosted beta, not before it. Self-host v0.1 is for people who can run a container, which means developers.

**With Meera: bank-API confirmation behind the paywall.** I strongly disagree here. It makes the free tier the fragile tier, and every free user whose companion missed a payment becomes a public "DirectUPI lost my money" post. Our brand is trust, so the trustworthy path has to be free where it costs us nothing. I'm with Rohan: **bank adapters stay open in self-host.** We charge for hosting, managing credentials, dues reminders, GST and Tally, support SLAs and onboarding help. (Your own table already lists "1 bank adapter" in the free Open Source plan, so we need to fix that inconsistency anyway.)

**With Meera: "we do not take KYC".** Kabir is right, and the line is dangerous. A zero-fee, zero-KYC UPI kit is a scam magnet. In hosted mode we do Kabir's light tiers (PAN plus OTP plus URL review, with category bans). The honest marketing line is *"no gateway risk team holding your money"*, not "no KYC".

**With Rohan: MVP size.** Your 25 person-weeks includes WooCommerce, a PhonePe/Paytm adapter and Helm. Per the above, I'd cut WooCommerce and Helm from v0.1 and treat the PhonePe Business adapter as a stretch goal. That gets us to roughly 20 person-weeks, about 10–12 weeks for two engineers. My original "8–10 weeks" was optimistic, and I'm revising it.

**With Rohan: refunds through bank payout APIs.** Your refunds module can execute payouts "if the adapter supports it". Kabir's red line is that refunds are initiated by the merchant from their own bank and we only record them. For v1 I side with Kabir: we generate a "pay this VPA ₹X" task and record the UTR. We don't initiate payouts until a lawyer has looked at it.

**With Kabir: "don't launch SMS-only".** I agree, but I'd go further. **Leave SMS out of the public build entirely.** Ship a Play Store build that uses only `NotificationListenerService` (bank or PhonePe Business notifications), as Rohan suggests. A sideloaded SMS-reading APK fails your trust test and mine. If that build fails Play review, we launch bank-only and accept a smaller first market.

**On Rohan's microservices point:** no disagreement. I never wanted microservices, and I withdraw my SQLite question. Postgres only, one image.

---

## 3. Conflicts and proposed resolutions

| # | Conflict | Positions | My proposed resolution | Founder decision? |
|---|---|---|---|---|
| 1 | Architecture | All: modular monolith | One image, Postgres only, api/worker modes | No, settled |
| 2 | First segment | Ananya: indie devs. Meera: coaching + WooCommerce. Rohan: pick one. Kabir: low-fraud only | **Distribution:** developers (self-host, GitHub). **First vertical:** coaching/education through 5–10 hand-held design partners on a closed cloud beta. WooCommerce follows with the public cloud | **Yes**: confirm the coaching vertical |
| 3 | Bank-first vs SMS-first | All: bank + companion, bank marketed as verified | Bank adapter is the product. Companion is notification-only, Play-listed, auto-confirms only up to ₹2,000 | Partly: which bank to approach first (needs real calls, see below) |
| 4 | Hosted cloud timing | Meera: main revenue, 70% of the model. Kabir: not PA by itself, but needs lawyer opinion + VAPT + KYC + kill switch. Ananya R1: Phase 2 | **Closed cloud beta at about month 3–4 for design partners only**, gated on a written lawyer opinion, VAPT, India-region hosting, KMS-held bank credentials and Kabir's tiered KYC. Public cloud follows | **Yes**: budget ₹1.5–4 L for the opinion plus VAPT, and accept the gate |
| 5 | Paywall placement | Meera: bank-API is paid. Rohan: adapters open | Adapters open; pay for hosting, add-ons, SLA, onboarding service | **Yes** (pricing is the founder's call), but I recommend this firmly |
| 6 | Merchant KYC | Meera: none. Kabir: tiered | Kabir's tiers in hosted mode; licence terms + bank-held KYC in self-host | No, adopt Kabir's |
| 7 | Refunds | Rohan: payout API optional. Kabir: never initiate | v1 records only; revisit after legal review | Later |
| 8 | Pitch | Ananya: "proof you got paid". Meera: "money lands instantly, no holds". Kabir: never "0% forever" | Merge (see section 4) | No |
| 9 | Licence | Rohan: AGPL/BSL core, MIT SDKs | Fine by me: AGPL core, MIT SDKs, plus an acceptable-use clause (Kabir) | **Yes** |
| 10 | Dues collection add-on | Meera: key revenue. Kabir: lending-collections risk | Allowed for fees, invoices and subscriptions. **Banned for loan EMIs** unless the merchant is an RBI-regulated entity | No, adopt the restriction |
| 11 | Lending referrals | Meera: month 18+. Kabir: digital lending rules | Out of scope for this plan; revisit with a lawyer | Later |

**Founder decisions still open:** (a) commit to coaching/education as the first vertical; (b) the legal and security budget, and the rule that cloud doesn't launch without them; (c) the pricing principle in row 5; (d) the licence; (e) team size, since 2 engineers for about 12 weeks is the plan's assumption; (f) someone, likely the founder, makes the first 3–4 bank calls this month (Yes Bank, ICICI, IDFC First, AU SFB per Kabir) to learn which one will issue collection-API credentials to a merchant running third-party open-source software. Rohan flagged that this could kill the self-host plus bank-API story, so it's the **single biggest unknown** and has to be answered before engineering commits to an adapter.

---

## 4. Where I've changed my position

1. **Pitch.** Meera convinced me that "save 2%" dies the day gateways go 0% on UPI. New one-liner: *"UPI payments straight into your own bank, confirmed by your bank. No gateway holding your money, no settlement wait. Self-host in 10 minutes."* Price only gets a supporting line: "no per-transaction platform fee".
2. **First customer.** Was: indie developers, full stop. Now: developers as the distribution channel, coaching/education as the first vertical and first revenue (via the cloud beta), and WooCommerce next.
3. **Hosted cloud.** Was: Phase 2, vague. Now: a closed beta at about month 3–4, behind Kabir's gate. Meera is right that without it there's no business, and Kabir is right that it needs a legal opinion first.
4. **Companion app.** Was: "SMS and notification". Now: notification listener only, Play-listed, ₹2,000 auto-confirm cap, and the merchant sees "device-observed" on every payment it confirms.
5. **Timeline.** Was: 8–10 weeks. Now: 10–12 weeks for v0.1 without WooCommerce or Helm, plus bank calendar time we don't control.
6. **Metrics added:** bank-verified activation within 30 days (Meera's 30% pivot trigger), and false-positive confirmations held at zero across *both* tiers, audited by reconciling against the nightly bank statement.

What I'm **not** giving up: a developer-grade 10-minute sandbox, zero false "paid" events, no screenshot uploads, and the "Needs attention" queue as the heart of the dashboard.
