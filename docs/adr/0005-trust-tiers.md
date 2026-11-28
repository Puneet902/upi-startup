# ADR-0005: Confirmation trust tiers and caps

**Decision.** Every credit carries a trust tier: `bank_verified`, `provider_verified` (both require lookup
confirmation; auto-confirm up to merchant cap, default ₹1 lakh), `device_observed` (companion; auto-confirm ≤ ₹2,000),
`simulated` (test mode only). Payer UTR claims, browser returns and screenshots never confirm.

**Consequences.** + Zero-false-paid target is achievable and auditable. − Some genuine payments wait for human review
(above caps, mismatches); the Needs Attention queue is a first-class product surface.
