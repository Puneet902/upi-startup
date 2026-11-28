# ADR-0002: Never touch funds

**Context.** Becoming a Payment Aggregator requires RBI authorisation (₹15 cr net worth to apply, escrow, audits).
Under the RBI (Regulation of Payment Aggregators) Directions, 2025, a PA receives funds into escrow and settles to
merchants.

**Decision.** The platform never receives, holds, pools, splits, nets, settles, refunds or pays out money, and never
issues VPAs. Money always moves payer bank → merchant's own bank. Our fees are invoiced separately and collected
through a licensed gateway as our own revenue. No code path may initiate a funds movement.

**Consequences.** + Stays a technology service provider (to be confirmed by gate G2). − No refunds/payouts features;
merchants refund from their own bank (we can record it). − Depends on merchants' own bank/PhonePe relationships.

**Status.** Accepted. Changing this requires founder + lawyer sign-off and a new ADR.
