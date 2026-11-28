# ADR-0004: NATS JetStream with transactional outbox/inbox

**Context.** Services must react to each other's facts reliably without distributed transactions.

**Decision.** NATS JetStream (R3, file storage) for events; producers write to an `outbox` table in the same
transaction as the state change and a relay publishes; consumers dedupe with an `inbox` table and use explicit ack,
bounded redelivery and DLQs. Kafka was considered and rejected for now (heavier to operate for a small team); the
envelope and outbox make a later switch possible.

**Consequences.** + At-least-once delivery with exactly-once effects. − Events are unordered across subjects;
consumers must tolerate reordering (state machine checks, version fields).
