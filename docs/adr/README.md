# Architecture Decision Records

Format: Context → Decision → Consequences → Status. New decisions get the next number; superseded ADRs stay, marked
"Superseded by ADR-XXXX".

| ADR | Title | Status |
|---|---|---|
| [0001](0001-microservices.md) | Microservices with strict data ownership | Accepted |
| [0002](0002-never-touch-funds.md) | Never touch funds | Accepted |
| [0003](0003-database-per-service.md) | Postgres database per service, RLS for tenants | Accepted |
| [0004](0004-events-nats-outbox.md) | NATS JetStream with transactional outbox/inbox | Accepted |
| [0005](0005-trust-tiers.md) | Confirmation trust tiers and caps | Accepted |
| [0006](0006-test-and-live-modes.md) | Test and live modes inside one production platform | Accepted |
| [0007](0007-hosted-first.md) | Hosted SaaS first, self-host later | Accepted |
