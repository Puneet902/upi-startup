# 07. Fraud, scams and abuse

## 1. Scam threat model

| Threat | Who | Likelihood | Impact | Controls |
|---|---|---|---|---|
| Fake payment screenshot | Payer | High | High | Screenshots never accepted; paid only from verified source |
| Fake "payment success" redirect / tampered checkout | Payer | High | High | Checkout status from server via SSE; return_url gets order id only, merchant must verify via API/webhook |
| Typed fake UTR | Payer | Medium | Medium | UTR claim is a hint; triggers lookup; never confirms |
| Replay of a real old credit | Payer/attacker | Medium | High | UTR unique forever; time windows; duplicate case |
| Spoofed SMS / notification on companion device | Attacker with device access | Low–Med | Medium | Whitelisted packages, signed parser packs, device signing, ₹2,000 cap, cross-check with sweeps when available |
| QR swap at shop / fake QR | Third party | Medium | High | Dynamic QR per order on checkout; payer sees payee name; payee mismatch → security review |
| Account takeover → payee change | Attacker | Medium | Critical | Step-up 2FA, 24 h cooling, alerts to all admins + email, VPA verification |
| Merchant runs a fake shop / scam | Merchant | Medium | High (reputational, legal) | KYC tiers, volume caps, banned categories, abuse reports, velocity rules, kill switch |
| Money mule / laundering through merchant | Merchant | Low–Med | High | Caps per tier, unusual pattern rules (many payers → one VPA, round amounts, night bursts), ops review, law-enforcement process |
| Illegal betting / lending / crypto via platform | Merchant | Medium | Critical | Banned list, category checks at KYC, URL review, keyword + pattern rules, immediate kill switch |
| Refund fraud ("I paid twice, refund me") | Payer | Medium | Medium | Ledger shows every credit; duplicates flagged; merchant refunds from own bank after checking |
| Insider marks orders paid | Staff | Low | Critical | No admin "mark paid"; review resolution only by merchant users; maker-checker; audit |

## 2. KYC tiers
| Tier | Requirements | Allows |
|---|---|---|
| T0 | Email verified, 2FA | Test mode only |
| T1 | PAN verified, bank account name match with payee, category allowed, phone verified | Live; ₹5 lakh/month; per-order ≤ ₹1 lakh |
| T2 | GSTIN or Udyam, business address, website/app reviewed | ₹50 lakh/month |
| T3 | Manual review, call with owner | Custom caps, enterprise |
Automated via KYC vendor APIs (PAN/GSTIN verification, ~₹2–5 per check [quote]); target < 10 minutes for T1.

## 3. Banned categories (hosted and onboarding service)
Real-money gaming/betting (Online Gaming Act 2025); crypto/VDA P2P; forex/binary options and anything on RBI's Alert
List; unregulated lending, instant loans, loan recovery; chit funds, MLM, ponzi "investment plans"; task/part-time
job schemes; adult content; weapons; drugs/pharma without licence; tobacco/vapes; counterfeit goods;
astrology/"miracle" prepayments (default refuse); unlicensed escort/dating; donations without registered-trust status.

## 4. Abuse lane
- "Report this merchant" on every checkout and receipt → risk-service → ops queue.
- Named abuse owner, **24 h SLA**; severe reports (fraud in progress) can trigger immediate kill switch by one
  operator, release needs two.
- Law-enforcement requests: documented process (verify request, preserve data, respond via legal counsel, log).

## 5. Rules engine (initial set; tune with data)
- Volume > 3× 30-day baseline in 24 h → flag.
- > 20% unmatched credits over 7 days → flag.
- Payee change followed by > 2× volume in 48 h → restrict + review.
- ≥ 3 abuse reports in 7 days → restrict; ≥ 1 credible fraud report → review within 4 h.
- Orders clustered just below caps → flag.
- New merchant (< 14 days) exceeding 50% of tier cap → review.
All rule hits are logged to the audit log with inputs, so decisions are explainable.

## 6. Red lines (never)
1. Never receive, hold, pool, split, net or settle funds; never issue VPAs.
2. No payouts in v1; later only refund *records* — money always moves from the merchant's own bank by the merchant.
3. Never confirm from client return, screenshot, or UTR claim.
4. No banned categories; no lending or loan-recovery use.
5. No "verified" badge on unverified merchants.
6. No marketing that promises "0% forever" or "account freeze refuge".
7. Companion data never used for credit scoring or sold.
