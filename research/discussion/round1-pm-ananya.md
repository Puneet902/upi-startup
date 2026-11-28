# Round 1: Opening position by Ananya (Product Manager)

My lens: the people who will actually use this. That means the developer wiring it in, the merchant who just wants to know "did I get paid?", and the payer standing at a checkout with a phone in hand. I'm also the one who has to keep scope small enough that a small Hyderabad team can ship something trustworthy.

One sentence on where I land, so the rest makes sense: **we are not selling "free payments". We are selling "proof that you got paid", for money that never leaves your own bank.** The UPI link is easy and anyone can build it. Confirmation, reconciliation and the "something went wrong" flows are hard, and that's the product.

---

## 1. Target users and personas

**Persona A: Indie / small-team developer ("Arjun").** Builds SaaS, course sites, booking apps or D2C stores in FastAPI, Node, Next.js or Django. He has used Razorpay. He's annoyed by the 2% + GST, by KYC back-and-forth, and by settlement delays (T+2). He's comfortable running a Docker container and wants an API that looks like Stripe's: create an order, get a webhook, done.

**Persona B: Non-technical small merchant ("Lakshmi").** Runs a tuition centre, a home bakery, a salon, a clinic or an Instagram clothing store. She takes UPI today through a static QR and checks her PhonePe Business app or bank SMS by hand to see who paid. Her pain isn't the fee, since a static QR is already free. Her pain is **matching payments to customers**: "Who sent ₹1,500? Was it Priya's fees or someone else?" She will never run a server.

**Persona C: Mid-size business ("Vikram, finance head").** Does ₹50 lakh to ₹5 crore a month and already holds a current account at ICICI, HDFC, Axis or Yes Bank. At 2%, ₹1 crore a month means ₹2 lakh a month in fees, so savings are material for him. He cares about reconciliation, GST invoices, Tally export, refunds, audit trails and a vendor that won't disappear.

**Who first: Persona A, the developer, with Persona C's bank setup as the reference path.** My reasons:
- Developers can self-host, which is the founder's thesis and our legal shield (we never touch funds).
- They tolerate rough edges in v0 and give sharp feedback. They spread tools through GitHub, X and dev communities for free.
- Lakshmi is the bigger market but needs a hosted product, a mobile app and hand-holding with bank onboarding. That's Phase 2.
- Vikram pays the most but has the longest sales cycle and will ask about compliance before he asks about features. Kabir needs to tell us what we can honestly promise him.

Specifically, the first segment is **developers selling digital goods or services in India at ₹200 to ₹5,000 per ticket**: courses, SaaS subscriptions (one-time for now), event tickets, consultations. There's no shipping and no COD, refunds are rare, and both parties are online at the moment of payment.

## 2. Problem statement and job to be done

**JTBD (developer):** "When my customer wants to pay, I want to collect via UPI straight into my bank and get a confirmation my backend can trust, without paying 2% or waiting for settlement."

**JTBD (merchant):** "When money comes in, I want to know automatically who paid and for what, so I can deliver and stop scrolling SMS."

**Why existing gateways fail them:**
- Fees of about 2% + GST on UPI, even though UPI P2M carries zero network MDR. The promo offers (90 days or ₹5 lakh) expire.
- Funds pass through the gateway's nodal account, which brings T+1/T+2 settlement and the risk of holds or account freezes.
- KYC friction and rejections for small or new businesses and certain categories.
- Lock-in: your payment data sits on their platform.

**Why the hobby SMS projects fail them:**
- Their confirmation isn't trustworthy. Their own docs say SMS or email matching isn't a settlement guarantee. One delayed SMS, one OEM killing the background app, or one bank changing its SMS format, and orders get stuck.
- There's no refund flow, no reconciliation, no dashboard worth showing an accountant, and nobody to call when it breaks.
- They usually route money into personal VPAs, which risks freezes.
- They look like weekend projects, and nobody puts their revenue on a weekend project.

## 3. What makes us unique

**One-line pitch:** *"UPI payments straight to your bank, with bank-verified confirmation. Self-host it in 10 minutes. No gateway in the middle."*

The positioning has three pillars:
1. **Direct money.** Funds go payer bank to your bank, every time. We never hold funds, by design and by architecture.
2. **Verified confirmation, with honest tiers.** We confirm through the best channel the merchant has and say clearly how strong it is:
   - **Bank-verified**: bank collection API or webhook (ICICI, HDFC, Axis, Yes).
   - **Provider-verified**: PhonePe Business, Paytm for Business.
   - **Device-observed**: Android companion reading credit SMS or notifications, labelled as best-effort.
   Every payment record shows its confirmation tier. No competitor is this honest, and that honesty is the trust signal.
3. **Production plumbing included**: unique-amount and reference matching, a reconciliation report, the stuck-payment flow, refund tracking, an audit log, and webhooks with retries and signatures.

The unique thing isn't "zero fee", because static QRs are already zero fee. It's **one SDK that normalises many confirmation sources into one trustworthy "paid" event.**

## 4. End-to-end user journeys

### (a) Developer integration in under 10 minutes
1. `docker run -p 8080:8080 directupi/server` (or a one-click deploy button for Railway, Render or Fly). The first boot opens a setup wizard at `localhost:8080/setup`.
2. The wizard asks for a merchant VPA (validated as a business VPA where possible), a display name, and a confirmation source (pick bank, provider, or "companion app for now"). It then generates an API key and a webhook secret.
3. `pip install directupi` / `npm i directupi`, then:
   - `client.orders.create(amount=499, ref="order_123")` returns `{upi_link, qr_svg, checkout_url, expires_at}`
   - Redirect the payer to `checkout_url`, or embed our drop-in `<directupi-checkout>` web component.
4. Receive a signed `payment.confirmed` webhook with `confirmation_tier`. A test mode with a "simulate payment" button lets him finish integration before connecting a bank.

Ten minutes means the sandbox flow, end to end. Bank onboarding takes days and we should say so up front, not hide it.

### (b) Non-technical merchant, no server (Phase 2)
Lakshmi signs up on a hosted version, enters her business VPA, and installs the companion app (or connects her bank). She gets a **payment link page** and a **printable dynamic-QR standee** flow: she types ₹1,500 and "Priya - Nov fees" on her phone, and the customer scans a QR showing exactly that amount and reference. Lakshmi's phone then shows "Priya paid ₹1,500 ✓". There are no APIs and no code. Money still goes straight to her bank. Meera, this is probably the WhatsApp-native wedge.

### (c) Payer checkout
- **Phone:** a checkout page shows the amount, merchant name and app buttons (PhonePe, GPay, Paytm, "Other UPI app"). Tapping one opens `upi://pay?...` with the amount pre-filled and locked. On return, we show "Checking with bank..." with a live status and **never** show success from the app return alone.
- **Desktop:** a large QR with a countdown timer (say 10 minutes), the exact amount, and "Scan with any UPI app". The page polls status and flips to success automatically.
- **Trust details:** the payee name shown in the UPI app must match the merchant name on the page, so we warn if the VPA name differs. There's no screenshot upload, ever.

### (d) When things go wrong
- **Payment stuck (paid but not confirmed):** after the timer, the payer sees "We haven't received confirmation yet. If money was debited, don't pay again. Enter your UPI reference (UTR) and we'll verify." The UTR goes into a **pending verification queue**. The merchant dashboard matches it against bank or companion data, and anything still unmatched becomes a manual-review item. Our message to the payer: if it's debited and doesn't reach the merchant, your bank auto-reverses within the NPCI timelines. Kabir should confirm the exact TAT wording.
- **Wrong amount** (payer edits it, or pays ₹450 instead of ₹450.07): mark it `amount_mismatch` and never auto-confirm. The merchant can accept, refund, or ask for the difference.
- **Duplicate payment:** detect two credits against one order and flag for refund.
- **Refund:** we can't push money (we don't hold it). The MVP flow is "Refund initiated" in the dashboard, which generates a UPI link *from merchant to payer* for the merchant to tap and pay, then tracks it to "refunded" once confirmed. With bank APIs (Phase 2+), refunds can go through the bank's payout API where available.
- **Webhook failure:** retries with backoff, a replay button, and an idempotent event ID.

## 5. Setup simplicity: what it should feel like

- **One command, one wizard.** `docker compose up` or a deploy button. There should be no YAML editing before the first payment. Config lives in a single `directupi.toml` / env vars for those who want it.
- **CLI:** `directupi init`, `directupi test-payment 1.00` (makes a real ₹1 payment to yourself and shows the whole loop), `directupi doctor` (checks VPA, webhook reachability, confirmation source health, clock skew), and `directupi logs`.
- **Dashboard (bundled, self-hosted):** today's collections, a payments table with confirmation tier badges, a "Needs attention" queue (stuck, mismatched, duplicates), refunds, and CSV/Tally export. The first screen is a checklist: VPA ✓, confirmation source ✓, test payment ✓, webhook ✓.
- **Docs:** a 5-step quick start with copy-paste code in Python, Node and PHP, a "choose your confirmation source" decision page with honest pros and cons, and a "talk to your bank" kit (an email template to the relationship manager asking for UPI collection API and webhook access).
- **A health indicator that never lies:** if the companion app hasn't checked in for 5 minutes, the dashboard and checkout say so, and new orders show "confirmation may be delayed".

## 6. MVP scope vs later (ruthless)

**MVP (v0.1, about 8 to 10 weeks):**
- Self-hosted server (Docker) with Postgres, an orders API, intent links and QR, a hosted checkout page, and signed webhooks.
- Python and Node SDKs.
- **Two** confirmation sources only: (1) **one bank** collection API, whichever bank Kabir and Rohan think is the most accessible to onboard (ICICI or Yes are candidates, assumption to verify), and (2) the Android companion app (SMS and notification) as the fallback tier.
- Unique amount/reference matching, expiry, the stuck-payment UTR flow, mismatch and duplicate flags.
- A minimal dashboard: payments, needs-attention, CSV export.
- Manual refund tracking (merchant-pays-back link).

**Explicitly NOT in MVP:** hosted cloud, Shopify/Woo plugins, GST invoices, Tally sync, AutoPay or subscriptions, multi-bank, iOS anything, a merchant mobile app, collections or reminders, lending, and multi-merchant/marketplace splits (that one may never ship: holding or splitting funds is PA territory).

**Phase 2:** hosted version for Lakshmi, a WooCommerce plugin, a second and third bank, PhonePe/Paytm business API connectors, GST invoices, Tally/Zoho export.
**Phase 3:** UPI AutoPay via bank mandates, payment links over WhatsApp, the enterprise tier for Vikram, partner bank referral programme.

**Success metrics:**
- Activation: % of installs completing a real ₹1 test payment within 24h (target 40%+). Median time to first sandbox payment under 10 minutes.
- Trust: **confirmation accuracy**, meaning false positives (marked paid but not received) = 0, which is non-negotiable. False negatives (paid but stuck >10 min) under 1% on the bank tier and under 5% on the companion tier.
- Median time from payment to confirmation: under 10s bank, under 60s companion.
- Adoption: 50 merchants processing real payments in 3 months, 10 of them on bank-verified confirmation.
- Retention: weekly active merchants at week 8. GMV processed (ours to observe only if the merchant opts into telemetry).

## 7. Open questions

**For Kabir (risk and compliance):**
1. Does a self-hosted SDK *plus* an optional hosted cloud (where we see payment data but never funds) keep us a TSP in both cases? Where exactly is the line?
2. Can a sole proprietor realistically get a bank's UPI collection API, or is it current-account + minimum-balance only? Which bank is friendliest for small merchants?
3. Does reading SMS/notifications via a companion app create Play Store policy or DPDP Act problems? Can it even be listed on Play Store with SMS permissions?
4. What do we tell payers about failed or debited-but-not-credited payments without making promises we can't keep?
5. Is the "unverified 0.4% MDR above ₹2,000" real, and how does it change our pitch?

**For Rohan (architecture):**
1. Can the self-hosted server be a single container (app + SQLite option) for tiny merchants, with Postgres for serious ones?
2. How do we push updates and security patches to self-hosted installs we don't control?
3. How do we design the confirmation-source plugin interface so adding a bank is a week, not a quarter?
4. Can the companion app be made reliable against Android battery killers (Xiaomi, Oppo, Vivo)? What's the honest uptime?

**For Meera (growth and business):**
1. If the SDK is free and self-hosted, what exactly do people pay for in year one? Hosted plan, bank-onboarding service, or support SLA?
2. Is our real wedge developers (my bet) or WhatsApp-first small merchants? Which gets us 50 paying users faster?
3. How do we answer "Razorpay is free for my first 90 days" and "PhonePe PG is free right now"?
4. Is there a bank partnership angle, where we bring banks current-account customers and they speed up our API onboarding?
