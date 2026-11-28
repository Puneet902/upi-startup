# Brief: DirectUPI (working name) — product discussion

## The idea (from the founder)
A developer drops our SDK / API key / code block into their own app. Our backend component is deployed on
THEIR infrastructure (self-hosted). When their customer pays, the customer is sent straight to PhonePe /
GPay / Paytm via a UPI link or QR, pays, and the money goes directly from the customer's bank to the
merchant's own bank account. A confirmation comes back and the order is marked paid. Goal: very, very cheap,
removing Razorpay-style gateways as the middleman.

## Founder context
- Small Indian startup in Hyderabad (also builds "Cluno", an AI meeting copilot desktop app).
- Existing stack they know: Python FastAPI backend, Supabase (Postgres), Electron apps, React/Vite websites
  on Vercel, Razorpay integration experience.
- Small team, limited capital. Not able to get an RBI Payment Aggregator licence (₹15 cr net worth to apply,
  ₹25 cr by year 3, PCI-DSS, audits).

## Facts established so far (research done, Nov 2026)
- UPI deep link format: `upi://pay?pa=<vpa>&pn=<name>&am=<amount>&tn=<note>&tr=<ref>&cu=INR`. Opens UPI apps on
  phones; shown as QR on desktop. Money goes payer bank → payee bank directly.
- Bank-account UPI P2M has had zero network MDR since Jan 2020 (government mandate). Gateways still charge a
  platform fee: Razorpay ≈ 2% + GST on UPI. Razorpay has a 0% offer for new merchants (90 days or ₹5 lakh GMV,
  for merchants activating on/after 1 Jul 2026). PhonePe PG has time-limited "free" offers.
- UNVERIFIED: one Razorpay post claims 0.4% UPI MDR on transactions > ₹2,000 (capped ₹300) from 15 Oct 2026.
  If MDR returns, the acquiring bank charges it even on direct payments — savings would then be the gateway
  platform fee, not the whole fee.
- NPCI has restricted P2P "collect" (pull) requests; design should use intent links / QR (push).
- Merchants must receive into a business/merchant VPA (current account). Banks can limit/freeze personal
  accounts receiving lots of commercial payments.
- Confirmation is the hard part. Never trust the client-side "success" from the UPI app return, and never trust
  user-uploaded screenshots (fake screenshots are common). Trustworthy options:
  1. Merchant's own bank UPI collection APIs / webhooks (ICICI, HDFC, Axis, Yes Bank etc. for current-account
     holders) — most reliable; needs bank onboarding.
  2. PhonePe Business / Paytm for Business merchant APIs — reliable but a (cheaper) middleman.
  3. Android companion app reading bank credit SMS / UPI app notifications, matched via unique paise amounts
     (₹450.07). Cheap, works for anyone, fragile.
- Legal framing (needs a fintech lawyer to confirm): if we never receive, hold or settle funds, we are generally
  a technology service provider, not a payment aggregator. Self-hosting strengthens this.
- Existing competition found:
  - Big gateways: Razorpay, Cashfree, PhonePe PG, PayU, Pine Labs, Juspay (also open-source Hyperswitch routing).
  - Hobby/early open-source zero-fee projects using SMS or Gmail parsing: YouPI PG, PayGate (Phloraxx), PipraPay,
    OwnPay (Android SMS companion), NoxPay; WordPress plugins Paisaify for UPI, FreeUPI, Knit Pay UPI,
    UPI QR Code Payment Gateway; Gmail-based UPI Ingestor and a Cloudflare zero-fee gateway. Their own docs say
    SMS/email matching is not a settlement guarantee and is not bank-backed.
  - Gap identified: nobody offers bank-API-first confirmation, one SDK across many banks, production quality
    (reconciliation, refunds, dashboard, GST invoices, fraud checks), and a trustworthy company behind it.
- Monetisation ideas discussed so far: free open-source SDK; flat monthly plans (₹0 / ₹499 / ₹1,999 /
  ₹10k+ enterprise); hosted "cloud" version for merchants who can't run servers (money still direct to merchant
  bank); add-ons (GST invoices, dues reminders/collections, UPI AutoPay via bank, Tally/Zoho/Sheets sync, CA
  reports); WooCommerce/Shopify/WordPress plugins; paid setup service for bank onboarding; later loan referrals
  to NBFCs and bank current-account referrals.

## Discussion rules
- Four participants, each with a distinct point of view. Argue honestly; disagree where you disagree.
- Be concrete and India-specific. Name real mechanisms, regulations, banks, costs, and numbers where you can;
  mark anything you're unsure of as an assumption to verify.
- Everything goes in Markdown files in this folder: `C:\Users\BOINA PUNEET\Downloads\clunoai\directupi-plan\`.
- Do NOT write code into any other repository. Do not contact external services except read-only web research.
