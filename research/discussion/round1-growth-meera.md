# Round 1 — Growth & Business Strategy (MEERA)

**Research note:** I could not run live web searches in this round because the search tool hit its usage limit. Every number below comes from figures I knew as of 2025–26, with the source page to re-check named next to it. Anything marked **[EST]** is my own estimate. Anything marked **[VERIFY]** must be checked before it goes into a deck. My position does not change if these numbers move by ±30%.

---

## 1. Market sizing: the market is huge, but our slice is small

**Top-down (UPI itself)**
- UPI handled roughly 20 billion transactions a month by mid/late 2025, worth about ₹24–25 lakh crore a month. Person-to-merchant (P2M) payments were about 60% of volume and growing faster than P2P. Source: NPCI product statistics, https://www.npci.org.in/what-we-do/upi/product-statistics **[VERIFY latest month; my EST for Nov 2026 is 22–25 bn/month]**.
- Most P2M volume is small-ticket QR payments at kirana shops (average ticket roughly ₹600–700 **[EST]**). Those shops already use PhonePe/Paytm/BharatPe soundboxes, and none of them will ever integrate an SDK. **That volume is not our market.**

**Bottom-up (merchants who have a website or app checkout and pay a gateway today)**

| Segment | Rough count in India | Notes |
|---|---|---|
| Udyam-registered MSMEs | 6+ crore (incl. Udyam Assist) | https://udyamregistration.gov.in dashboard **[VERIFY]**. Almost none are online checkouts |
| Active merchants on Razorpay | ~1 crore claimed (mostly payment links/QR) | Razorpay public claims **[VERIFY]** |
| Shopify stores in India | ~60–90k live **[EST]** | Third-party trackers (BuiltWith/StoreLeads) **[VERIFY]** |
| WooCommerce stores in India | ~1–1.5 lakh live **[EST]** | BuiltWith **[VERIFY]**. Skews small and price-sensitive. Best fit for us |
| Coaching/tuition centres | ~1–2 lakh organised, many more informal **[EST]** | Fees paid monthly or by term. Strong fit for "dues collection" |
| Clinics/diagnostic/dental | ~2–3 lakh private clinics **[EST]** | Mostly pay in person at a counter QR; online booking deposits are the opening |
| Indian SaaS/indie devs/creators selling online | ~50k–1 lakh **[EST]** | Early adopters; most likely to self-host |
| Event/college fests, NGOs, housing societies | Long tail | Seasonal, high-trust needs |

**Serviceable market [EST]:** about 3–5 lakh Indian businesses run a real online checkout or recurring fee collection, process ₹1–50 lakh a month, and would switch tools to save money or get better reconciliation. If we eventually win 1% of them (3,000–5,000 paying merchants) at about ₹1,200/month, that is **₹4–7 crore ARR**. It is a solid small company, not a unicorn on its own. Getting bigger depends on the add-ons (collections, AutoPay, accounting sync, lending referrals) and not on payments.

---

## 2. Competition: the "we're cheaper" pitch is fragile

**Where the incumbents stand**
- Razorpay standard plan charges about 2% + GST on UPI and cards. Its new-merchant offer is 0% for 90 days or ₹5 lakh GMV. https://razorpay.com/pricing **[VERIFY current numbers]**
- Cashfree, PayU and PhonePe PG price similarly, around 1.75–2%, and negotiate down to 0.5–1% for volume. PhonePe PG has run "zero fee" launch offers. **[VERIFY]**
- PhonePe Business, Paytm for Business and BharatPe give away free QR collection with a settlement dashboard and make money elsewhere (soundbox rent, loans, ads).
- The free hobby projects (YouPI, PipraPay, FreeUPI, Knit Pay UPI and the rest) already cost ₹0. The only things we can beat them on are trust and reliability.

**How the gateways will react**
1. **UPI goes to 0% for small merchants.** This is cheap for them because UPI is low-margin anyway, and they earn on cards, EMI, payouts and lending. I give this about a 40% chance within 24 months if direct-UPI tools gain visible traction **[EST]**. Our "save 2%" pitch dies the day it happens.
2. **UPI MDR comes back (e.g. the unverified 0.4% on transactions above ₹2,000).** That charge is levied by the acquiring bank, so our merchants pay it too. Our saving shrinks to "gateway markup only", maybe 0.5–1.5% instead of 2%. The pitch weakens but survives.
3. **They bundle.** Razorpay already sells invoicing, subscriptions, payment pages and payroll. They can drop a "direct UPI to your bank" mode into the Razorpay dashboard. **[ASSUMPTION: unlikely soon, because settlement float and data are core to them]**

**A pitch that still works if fees go to zero:**
> **"Your customer's money lands in your bank instantly. No settlement delay, no gateway holding your funds, no account freezes from a gateway risk team. Plus automatic reconciliation and dues collection that your accountant will love."**

The real pains that a 0% gateway price does not fix:
- **T+1/T+2 settlement and holds.** Gateways hold funds, put "risk holds" on accounts and freeze them. A frozen Razorpay account is a well-known horror story in Indian SMB forums. Money that lands directly in your bank cannot be held by a gateway.
- **Onboarding friction.** Gateway KYC takes days and rejects some categories (coaching, astrology, some services). We do not take KYC because we never touch the money. The merchant's bank already did KYC. **[Kabir to confirm this framing holds legally]**
- **Reconciliation and collections.** The tedious work is matching ₹450 from "RAMESH K" to invoice #331 and chasing the 30 students who have not paid fees. That is the product people pay for.

**Positioning:** we sell "UPI collections and reconciliation that pays straight into your bank", not "a cheaper payment gateway". Cheapness is the hook, and the workflow is what keeps merchants.

---

## 3. Business model options

| Model | Verdict | Why |
|---|---|---|
| **Open-core SDK** (free self-hosted core) | **Yes, as distribution** | Builds dev trust, helps the "we're only a tech provider" legal framing, and gets onto GitHub/HN. It produces no revenue by itself. |
| **Hosted SaaS** ("DirectUPI Cloud", money still goes direct to the merchant's bank) | **Yes, the main revenue engine** | 90% of SMBs cannot run a server. Self-hosted is for devs; cloud is for clinics and coaching centres. |
| **Flat monthly plans** | **Yes** | Predictable, and it reinforces "we don't take a cut of your money". A percentage fee also looks like aggregator economics, which is a legal optics problem. |
| **Per-transaction fee** | **Avoid as primary**; allow ₹0.50–1/txn only above the plan cap | A % of GMV invites comparison to gateways going to 0% and muddies the TSP framing. |
| **Add-ons** (GST invoices, dues reminders on WhatsApp, Tally/Zoho sync, CA reports, UPI AutoPay via bank) | **Yes, where margin and retention come from** | Collections and reminders alone could beat the payment layer. |
| **Paid setup / bank onboarding service** | **Yes, early** (₹2,999–₹9,999 one-time) | Opening a current account with UPI collection APIs at ICICI/HDFC/Axis/Yes is hard to do alone. Charging for it also pays for our sales time. |
| **Plugin sales** (Woo/Shopify) | Free plugin, paid plan | Paid plugins on WordPress.org are not allowed; use freemium with an upsell. Shopify India restricts third-party payment providers, so we must check whether a non-Shopify-Payments method is allowed. **[VERIFY: Shopify alternative payment provider rules]** |
| **Lending/bank referrals** | **Later (month 18+)** | Referral fees for current accounts (₹500–2,000 per account **[EST]**) and NBFC loans (0.5–2% of disbursal **[EST]**). Only works once we hold cash-flow data with merchant consent. Needs Kabir's review (DLG/digital lending rules). |

### Recommended pricing (launch)

| Plan | Price | Who | Includes |
|---|---|---|---|
| **Open Source** | ₹0 | Devs, self-host | Core SDK, intent/QR, SMS-companion confirmation, 1 bank adapter, community support |
| **Starter (Cloud)** | ₹0 | Try-out | 100 confirmed payments/month, DirectUPI branding on the pay page, 1 user |
| **Growth** | ₹699/mo (₹6,999/yr) | Small shops, tutors, clinics | 2,000 payments/mo, bank-API confirmation, dashboard, refund tracking, GST invoices, CSV export |
| **Business** | ₹2,499/mo | Coaching chains, D2C brands | 15,000 payments/mo, WhatsApp dues reminders, Tally/Zoho sync, multiple bank accounts, 5 users, webhooks SLA |
| **Enterprise / Self-host Pro** | from ₹15k/mo | Larger merchants, platforms | Support SLA, all bank adapters, audit logs, white-label, on-prem help |
| Add-ons | ₹199–999/mo each | | WhatsApp reminders (pass-through message cost + margin), UPI AutoPay, CA report pack |
| Setup service | ₹2,999 / ₹9,999 | | Bank API onboarding assistance, plugin install |

**Rationale:** ₹699 is below one month of gateway fees for a merchant doing about ₹50k/month GMV (2% = ₹1,000), so the hook works today. The free tier is capped by **count of confirmed payments**, not GMV, so we never look like we take a share of money. **Bank-API confirmation sits behind the paywall.** SMS-companion confirmation stays free and is clearly labelled "best effort". That gives us a natural upgrade path and keeps us honest about reliability.

---

## 4. Unit economics (all **[ASSUMPTION]**)

**CAC by channel**
| Channel | CAC estimate | Notes |
|---|---|---|
| GitHub/HN/Reddit/dev Twitter (organic) | ₹0–500 | Brings devs; conversion to paid is low (2–4%) |
| WordPress.org plugin directory + SEO ("UPI payment WooCommerce without gateway") | ₹500–1,500 | Best scalable channel for Woo |
| CA/accountant and Tally partner referrals (20% recurring rev-share) | ₹1,500–3,000 effective | High trust, slower |
| Vertical software vendors (coaching ERP, clinic software) as embedded partner | ₹500–1,000 per merchant | Few deals, many merchants each |
| Paid ads (Google/Meta) | ₹4,000–8,000 | Avoid until conversion is proven |
| Direct sales (founder-led, Hyderabad) | ₹5,000–10,000 | OK for the first 30 customers only |

**Blended assumptions (year 1):** ARPU ₹1,000/month (mix of Growth and Business plus add-ons and amortised setup fees). Gross margin about 80% (hosting, SMS/WhatsApp pass-through, support). Monthly logo churn 4% in year 1, falling to 2.5% by year 3; SMB tools in India churn high. Blended CAC ₹2,500.
- **Payback:** ₹2,500 / (₹1,000 × 0.8) ≈ **3.1 months**. Healthy.
- **LTV at 4% churn:** ₹800 / 0.04 = ₹20,000 → LTV:CAC ≈ 8. That looks too good, so I distrust it. Real risk sits in activation, because bank onboarding may take weeks and many signups will never go live.

**Revenue scenarios (paying merchants at period end / ARR)**

| | Month 12 | Month 24 | Month 36 |
|---|---|---|---|
| Conservative | 150 / ₹15 L | 600 / ₹65 L | 1,500 / ₹1.8 Cr |
| Base | 400 / ₹45 L | 1,800 / ₹2.2 Cr | 4,500 / ₹6 Cr |
| Optimistic | 1,000 / ₹1.2 Cr | 5,000 / ₹6.5 Cr | 12,000 / ₹17 Cr (incl. referral income) |

Base case assumes ARPU rises to about ₹1,100 by year 3 as add-ons attach. The conservative case is roughly break-even for a 4–5 person team in Hyderabad (₹1.2–1.5 Cr/year burn **[EST]**). Optimistic needs a vertical-software or bank distribution partner.

---

## 5. Go-to-market: first 100 customers

**Pick one wedge first. My recommendation is coaching/tuition centres plus WooCommerce sellers.** Coaching has recurring fees, chronic unpaid dues and gateway KYC friction. WooCommerce has a self-serve install path and price-sensitive owners.

**Launch sequence**
1. **Months 0–2, design partners (10).** Founder network in Hyderabad: 5 coaching centres, 3 Woo stores, 2 clinics. Do the bank onboarding for them by hand, free. Learn which banks actually say yes.
2. **Months 2–3, open-source launch.** GitHub repo with a sharp README ("Accept UPI into your own bank. Zero gateway. Bank-confirmed."), then Show HN, r/developersIndia, r/IndianStartups, Hasgeek/IndieHackers India, Python/FastAPI and Laravel India communities, and a Twitter/X build-in-public thread. Goal: 1,000 stars and 50 self-host installs.
3. **Month 3, WordPress.org plugin** plus 10 SEO articles ("Razorpay alternative for small business", "UPI payments without payment gateway", "how to stop Razorpay account freeze"). Woo plugin reviews compound over time.
4. **Months 3–6, partners.** Sign 10 CA firms and 5 Tally partners with a 20% recurring rev-share. Approach 3 coaching-ERP / clinic-software vendors (many small Indian vendors on IndiaMART/Capterra) for an embedded integration. One vendor deal could bring 200+ merchants.
5. **Month 6+, seasonal plays.** College fest organisers (ticketing, Hyderabad colleges first), housing-society maintenance collection, NGOs (donations straight to bank, 80G receipts as an add-on).

**Content:** a public "Gateway fee calculator" (enter GMV, see what you pay Razorpay vs us). An "Account frozen?" guide. Monthly transparency posts on uptime and confirmation accuracy per bank. Trust is the product, so publish the numbers.

**Partnership to chase hardest:** one bank (Yes Bank, ICICI or a fintech-friendly small finance bank) that lets us standardise current-account + UPI collection API onboarding for our merchants. That turns a 3-week setup into 3 days.

---

## 6. Moat: weak now, real later

- **Today:** close to none. The UPI intent link is public, and hobby projects already exist.
- **Bank integrations (strongest):** each bank's collection API, onboarding process and quirks take months to integrate. Six banks behind one SDK, with a tested reconciliation engine, is hard for hobbyists to copy and not interesting enough for gateways to bother with.
- **Trust and brand:** "the company that never touches your money" plus published reliability stats. In payments, trust compounds.
- **Workflow lock-in:** once dues reminders, GST invoices and Tally sync run through us, switching hurts, even if a gateway is free.
- **Distribution partners:** CA networks and vertical software embeds are relationships, not code.
- **Data (later, consent-based):** cash-flow history enables lending referrals. It is valuable but regulated, so handle with care.

---

## 7. When I would say "pivot"

- **Bank access fails:** if after 6 months we cannot get at least 2 banks to give our merchants collection APIs/webhooks without per-merchant heroics, we are stuck on SMS-parsing, which is the hobby-project tier, and there is no business there.
- **Activation below 30%:** if fewer than 30% of signups go live within 30 days because bank onboarding is too painful.
- **Gateways go 0% and our retention drops:** if month-3 retention falls below 70% after a major gateway goes 0% on UPI, the workflow value is not real.
- **Legal opinion** says the hosted cloud version (or confirmation-relay) makes us a PA/PA-CB or needs a licence we cannot get.
- **ARPU stuck below ₹400:** then we are a hobby tool, and the better move is pivoting to a pure "collections and reconciliation" SaaS that works with any gateway or bank.

My fallback pivot is the same product minus the payment rail: **"dues collection + reconciliation for Indian SMBs"** that sits on top of whatever they already use. That holds up better against gateways going 0%.

---

## 8. Questions and challenges

**ANANYA (PM)**
- Will you commit to **one vertical wedge** for the MVP? I argue coaching centres + WooCommerce. "Every developer" is not a go-to-market.
- Is the MVP "payments" or "dues collection"? I suspect coaching owners would pay for the reminders before the checkout.
- What is the activation definition: first bank-confirmed payment within 7 days?

**KABIR (Risk/Compliance)**
- Does the **hosted cloud** version break the TSP framing? Our revenue depends on cloud. If only self-host is safe, my numbers fall by roughly 70%.
- Can we skip merchant KYC entirely, or will banks and NPCI expect us to screen merchants (gambling, scams) as a condition of API access?
- Is flat-fee pricing materially safer than % pricing in a regulator's eyes?
- What do lending referrals trigger under RBI digital lending guidelines (LSP obligations)?

**ROHAN (Architect)**
- How long does each **bank adapter** take to build and maintain? Bank integrations are our whole moat, so I need cost per bank.
- Can the same codebase power self-host and multi-tenant cloud without doubling the work?
- What is realistic confirmation accuracy for the SMS companion (free tier)? If it is below 98%, should it be free at all, given the brand risk?
- Unit cost per 1,000 confirmed payments on cloud (infra + SMS/WhatsApp)? I assumed 80% gross margin.
