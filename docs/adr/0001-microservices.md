# ADR-0001: Microservices with strict data ownership

**Context.** The founder wants isolation, independent deployability and blast-radius control for a payment-adjacent
system. The earlier discussion (research/) favoured a modular monolith for a small team.

**Decision.** Build microservices (docs/01 §3), split by data ownership and trust level. Mitigate complexity with one
service template, one shared library, one Helm chart, contract tests, and a strict build order (docs/13) so the system
works end-to-end early.

**Consequences.** + Critical paths (verification, matching, order, credential) are small, separately locked down and
deployed. + Independent scaling. − More operational work (mesh, GitOps, observability required from day one).
− Distributed failure modes; handled by outbox/inbox, idempotency and sagas (docs/08). − Local dev needs compose.

**Status.** Accepted (Nov 2026).
