# 14. Developer and merchant experience

## 1. Developer quickstart (target: 10 minutes)

1. **Sign up** at `dashboard.directupi.in`, verify email, set up 2FA. You land in **test mode** with keys ready.
2. **Install**
   ```
   npm install @directupi/node        # or: pip install directupi
   ```
3. **Set your key** (never in code):
   ```
   DIRECTUPI_SECRET_KEY=du_test_sk_...
   DIRECTUPI_WEBHOOK_SECRET=whsec_...
   ```
4. **Create an order and send the payer to checkout**
   ```python
   from directupi import DirectUPI
   du = DirectUPI()                                  # reads DIRECTUPI_SECRET_KEY
   order = du.orders.create(amount_paise=45000, reference="INV-1042", description="Class fee Nov")
   return redirect(order.checkout_url)
   ```
5. **Handle the webhook**
   ```python
   @app.post("/webhooks/directupi")
   async def hook(request: Request):
       event = du.webhooks.verify(await request.body(), request.headers["DirectUPI-Signature"])
       if event.type == "order.paid":
           mark_invoice_paid(event.data.object.reference)
       return Response(status_code=200)
   ```
6. **Test every case** from the dashboard or code: `du.test.simulate(order.id, "paid")`, `"paid_wrong_amount"`,
   `"paid_late"`, `"paid_twice"`, `"callback_lost"`, `"adapter_down"`.
7. **Local webhooks:** `npx @directupi/cli listen --forward-to localhost:3000/webhooks/directupi` (CLI tunnels test
   events to localhost; Phase 1.5).

## 2. Going live (merchant owner, no code)
1. Complete **KYC** (PAN, bank account, business details) — usually under 10 minutes.
2. Add your **payee UPI ID** (the business VPA where you receive money). Confirm with a ₹1 payment. It becomes active
   after a 24-hour safety period.
3. **Connect PhonePe for Business** (guided steps with screenshots; we never see your PhonePe password; you paste the
   API credentials PhonePe gives you once, and they're stored encrypted).
4. Add your **live webhook URL**, send a test event.
5. Make a **₹1 live payment** and watch it confirm.
6. Swap `du_test_sk_` for `du_live_sk_` in your server's environment. Done.

The dashboard shows this as a checklist; live keys appear only when every step is green.

## 3. No-code options (Phase 1–2)
- **Payment links:** create in dashboard, share on WhatsApp; payer opens checkout.
- **WooCommerce plugin**, Shopify manual payment flow (Phase 2).

## 4. Developer niceties
- Request log with request/response bodies (secrets redacted) for 30 days; event log with redelivery button.
- Errors with `doc_url` and copy-paste fixes.
- Postman collection and OpenAPI file downloadable.
- Status page and changelog with RSS.
- Sandbox never expires; test data can be wiped with one button.
