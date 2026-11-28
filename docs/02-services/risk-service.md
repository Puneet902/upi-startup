# risk-service

## 1. Purpose
Keeps bad actors off the platform and limits damage when one gets through: KYC tiers, banned categories, velocity
and anomaly rules, abuse reports, and the per-merchant **kill switch**. Full policy: docs/07.

## 2. API
| Method | Path | Notes |
|---|---|---|
| POST | `/kyc/submissions` | PAN, GSTIN/Udyam, business proof, website/app URL, bank account proof; via verification vendor APIs |
| GET | `/kyc/status` | Tier, missing items |
| POST | `/abuse-reports` | **Public** (link on checkout + receipt); captcha-free but rate-limited, honeypot field |
| POST | `/admin/killswitch/{merchant_id}` | admin-web, maker-checker, reason required |
| GET | `/admin/cases` | Review queue for ops |

## 3. Rules
- Tiers: **T0** (test mode only), **T1** (automated PAN + bank account name match + category check; live with
  monthly volume cap ₹5 lakh), **T2** (GSTIN/Udyam + website review; cap ₹50 lakh), **T3** (manual review; custom).
- Velocity rules (start simple, tune with data): order count/volume spikes vs 30-day baseline, many small orders
  just under caps, high unmatched-credit ratio, many late payments, many abuse reports, payee VPA change followed by
  volume spike. Outcome: `flag` (ops review), `restrict` (lower caps), or `suspend` (kill switch) — automatic
  suspend only for severe rules, otherwise human decision.
- Kill switch: stops new orders, shows neutral checkout message, keeps data, notifies owner, appealable.

## 4. Events
Publishes `risk.kyc.approved/rejected/needs_info`, `risk.flag.raised`, `risk.killswitch.engaged/released`.
Consumes order/match/merchant events for scoring.

## 5. Tests
Tier gating, rule evaluation fixtures, kill switch propagation end-to-end (< 30 s to stop new orders), abuse form
rate limits.
