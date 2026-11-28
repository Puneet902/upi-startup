# 08. Reliability, failure handling and observability

## 1. SLOs
| Service / journey | SLI | SLO |
|---|---|---|
| Order create API | success (non-5xx) ratio | 99.95% / 30 days |
| Order create latency | p95 | < 300 ms |
| Checkout page | availability | 99.95% |
| Credit → `order.paid` (PhonePe) | p95 latency | < 15 s |
| Webhook delivery | delivered within 24 h | 99.9% |
| False paid | count | 0 |
Error budgets drive release pace: if a critical SLO budget is exhausted, only reliability fixes ship until it recovers.

## 2. Patterns (mandatory)
| Pattern | Where | Why |
|---|---|---|
| Transactional outbox | Every producer | No lost or phantom events |
| Inbox / idempotent consumers | Every consumer | At-least-once delivery without double effects |
| Idempotency keys | All mutating APIs | Safe client retries |
| Conditional updates + DB constraints | State changes | Race safety without distributed locks |
| Advisory locks | Matching per merchant, ledger chain | Serialise only where needed |
| Timeouts everywhere | All I/O | No hanging threads |
| Retries with jittered exponential backoff | Idempotent calls/events | Ride out blips |
| Circuit breakers | Adapter calls, inter-service calls | Fail fast, protect dependencies |
| Bulkheads | Per-adapter worker pools, per-endpoint webhook queues | One bad merchant/adapter can't starve others |
| Dead-letter queues | Every consumer | Poison messages don't block streams |
| Graceful degradation | Edge, verification | Visible "confirming", never wrong |
| Health/readiness probes | Every pod | Kubernetes routes only to ready pods |
| Graceful shutdown | Every pod | Finish in-flight work, stop consuming, flush outbox (SIGTERM, 30 s) |

## 3. Failure catalogue
| Failure | Detection | Automatic response | Human response |
|---|---|---|---|
| Pod crash | Liveness probe | Restart, traffic to other replicas | Investigate if repeated |
| AZ outage | Node/RDS events | Multi-AZ failover (RDS ~1–2 min), pods rescheduled | Watch SLOs |
| RDS failover | Connection errors | Pool reconnect with backoff; requests 503 + Retry-After briefly | — |
| NATS node loss | Cluster health | R3 streams continue; outbox buffers if all down | Restore node |
| Redis loss | Errors | Fallbacks (docs/02 edge, identity) | Restore |
| Adapter outage | Circuit open, health check | Orders stay confirming; alert merchant; status page | Contact provider |
| Webhook endpoint down | Delivery failures | Retry schedule → DLQ → disable after 3 days | Merchant fixes, replays |
| Poison event | Repeated nack | DLQ + alert | Fix + replay tool |
| Bad deploy | Canary analysis | Auto rollback (docs/09) | Post-mortem |
| Data corruption / bad migration | Checks, ledger verify | Stop writes for affected service (feature flag) | PITR restore to new instance, replay events from ledger/stream |
| Region outage | Everything | — (single-region MVP) | DR: restore in ap-south-2 from backups (RTO 4 h, RPO 15 min) |
| KMS outage | Errors | Credential operations fail closed; orders stay confirming | Wait/escalate AWS |
| Clock skew | NTP monitor | Alert > 1 s | Fix nodes |

## 4. Backups and DR
- RDS automated backups + PITR (35 days), daily snapshot copied to ap-south-2, monthly restore drill (automated,
  verified by row counts + ledger chain verify).
- NATS: streams are transient (30 days); the system of record is each service DB + ledger.
- Targets: **RPO 15 min, RTO 4 h** for region loss (MVP); RPO ~0 / RTO minutes for AZ loss.

## 5. Observability
- **OpenTelemetry** traces across HTTP and NATS (context propagated in event headers); **Prometheus** metrics;
  **Loki** (or OpenSearch) logs; **Grafana** dashboards; **Alertmanager** → PagerDuty/Opsgenie + Slack.
- Golden signals per service (latency, traffic, errors, saturation) + business metrics (orders created/paid, attention
  rate, adapter lag, webhook backlog).
- Synthetic checks every minute (test mode): create order → simulate payment → expect webhook within 20 s.
- Alert policy: page only on SLO burn rate (multi-window) and security/critical invariants (any false-paid suspicion,
  illegal transition, ledger mismatch, payee mismatch spike); everything else is a ticket.
- Public status page (statuspage/instatus) with components per adapter.

## 6. Runbooks (create in `runbooks/` before launch)
Adapter outage · webhook backlog · DLQ replay · RDS failover · bad deploy rollback · data restore · key compromise
(API key, webhook secret, credential, KMS) · account takeover · kill switch · CERT-In reporting · DR region restore.
