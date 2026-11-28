# ADR-0003: Postgres database per service, RLS for tenants

**Decision.** Each service owns one Postgres database and one runtime user; no cross-service DB access. Multi-tenancy
is enforced by application filters **and** Postgres Row-Level Security keyed by `merchant_id` + `livemode` set per
transaction. Early on, databases may share one RDS instance (separate DBs/users); critical services move to dedicated
instances as load grows.

**Consequences.** + Strong isolation, clear ownership. − No joins across services: read models are built from events
when a service needs others' data (e.g. dashboard queries go to each owning service via BFF).
