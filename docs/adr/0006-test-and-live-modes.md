# ADR-0006: Test and live modes inside one production platform

**Decision.** Customers test in **test mode** of the production platform (Stripe-style), not in a separate sandbox
deployment. Mode is determined only by the API key; `livemode` is in every row, event subject, cache key and RLS
policy. The simulator adapter exists only in test mode. Our own dev/staging environments are separate and never hold
customer data.

**Consequences.** + Merchants test against exactly the code that runs live. + One go-live switch (keys). − Isolation
bugs are high-impact; covered by cross-mode tests for every resource (docs/10 §2).
