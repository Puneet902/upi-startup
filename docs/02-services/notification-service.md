# notification-service

## 1. Purpose
Sends human notifications to merchant staff: email (Amazon SES, ap-south-1), WhatsApp utility templates (Phase 2,
via Meta Cloud API, ~₹0.115/message passed through), optionally SMS for security alerts.

## 2. Notifications
| Trigger | Channel | Recipients |
|---|---|---|
| New attention case (batched every 5 min) | Email, WhatsApp | Finance, owner |
| Payee VPA added/changed, API key created, 2FA changed, new device login | Email (always, cannot be disabled) | All admins + owner |
| Adapter degraded > 5 min | Email | Developers, owner |
| Webhook endpoint failing / disabled | Email | Developers |
| KYC decision, kill switch | Email | Owner |
| Payment received (optional) | WhatsApp | Configured numbers |

## 3. Rules
Templates versioned in repo; variables escaped; no secrets or full VPAs; per-recipient rate limits; unsubscribe
for non-security categories; SPF/DKIM/DMARC (p=reject) on sending domain; bounce/complaint handling.

## 4. Tests
Template rendering/escaping, preference enforcement, security notices non-optional, dedupe of repeated events.
