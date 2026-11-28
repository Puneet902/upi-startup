# billing-service

## 1. Purpose
Bills merchants for **our software**: plans with included payments plus a flat per-payment overage, invoiced
monthly and collected separately. Pricing: docs/16. Never deducts anything from payment flows; never charges a
percentage of payment value.

## 2. Rules
- Usage = count of **live** `order.paid` events per merchant per billing period (dedupe by order id). Test mode is
  free and never metered.
- Plans: `payg`, `starter`, `growth`, `business`, `enterprise` (docs/16). Plan change prorated daily.
- Invoice on the 1st (IST) for the previous month: subscription + overage, GST 18% with our GSTIN, SAC code for
  software/IT services [CA to confirm]. PDF stored in S3; emailed.
- Collection of our fees: card/UPI AutoPay via a licensed gateway for our own revenue (e.g. Razorpay
  Subscriptions) — that is us paying a gateway for our income, separate from merchant payment flows.
- Dunning: reminders at day 3, 7, 14; at day 21 restrict to test mode only (never touch the merchant's live
  orders already created); reinstated on payment.

## 3. Events
Consumes `order.paid` (live), `merchant.*`. Publishes `billing.invoice.issued/paid/overdue`,
`billing.plan.changed`, `billing.restricted`.

## 4. Tests
Metering exactly-once with replayed events, proration, GST rounding (round half up to paise, per line), dunning
state machine, restriction never cancels existing live orders.
