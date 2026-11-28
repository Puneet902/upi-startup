# ADR-0007: Hosted SaaS first, self-host later

**Context.** Most target merchants can't run servers; microservices are hard to self-host. Revenue depends on hosting.

**Decision.** Launch as hosted SaaS (AWS Mumbai). Self-host / managed self-host is Phase 3 with a compose/Helm bundle,
only after the hosted platform is stable. Money still never touches us (ADR-0002).

**Consequences.** + Simplest merchant setup (API key only). + Recurring revenue. − We are a data processor (DPDP) and
must meet CERT-In duties; gates G2 and G3 apply before live.
