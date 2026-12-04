# Intellekt Academy — External Integration Guide (Stable Checkpoint)

## 1. Current Environment Configuration (Names & Modes Only — No Secret Values)
| Integration | Mode Variable | Active Value | Required Secret / Env Keys (stored in `.env`) |
|---|---|---|---|
| **DocuMind AI** | `DOCUMIND_MODE` | `remote_test` | `DOCUMIND_API_BASE_URL`, `DOCUMIND_ACADEMY_API_KEY`, `DOCUMIND_ACADEMY_MOCK_MODE=true` |
| **Google Sheets** | `GOOGLE_SHEETS_MODE` | `apps_script_test` | `GOOGLE_APPS_SCRIPT_URL`, `GOOGLE_APPS_SCRIPT_SECRET`, `GOOGLE_SHEETS_SPREADSHEET_ID` |
| **GenieCampus** | `GENIECAMPUS_MODE` | `mock` | `GENIECAMPUS_TEST_API_BASE_URL`, `GENIECAMPUS_READONLY_API_KEY`, `GENIECAMPUS_WEBHOOK_SECRET`, `GENIECAMPUS_WEBHOOK_ENABLED=false` |
| **WhatsApp Cloud API** | `WHATSAPP_MODE` | `mock` | `WHATSAPP_API_VERSION=v21.0`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_VERIFY_TOKEN` |

## 2. Hosted DocuMind AI Persistence Risks
- **Render Ephemeral Filesystem / Free-Tier Cold Starts:** Render free-tier web services spin down after inactivity (causing 20–40s cold-start latency) and any local container filesystem storage is ephemeral across redeploys.
- **Database & PDF Storage:** If DocuMind AI stores PDFs on local disk rather than S3/R2 object storage, or uses a free-tier PostgreSQL instance with retention limits, older `document_id` PDFs could become unavailable after a redeploy/reset.
- **Mitigation in Intellekt Academy:** PostgreSQL (`payments`, `students`) remains the authoritative local ledger; `billing_queue` persists failed receipt requests safely; and `/api/v1/receipts/documents/{document_id}/pdf` proxies PDFs cleanly without caching expiring tokens.

## 3. WhatsApp Business Cloud API TEST Requirements (No Live Messages Sent Yet)
Before switching `WHATSAPP_MODE` from `mock` to `live`/`test`:
1. **Meta Business App & Test Number:** Provision `WHATSAPP_PHONE_NUMBER_ID` and a system-user `WHATSAPP_ACCESS_TOKEN` in Meta Developer Portal.
2. **Approved Message Templates:** Submit and approve templates for `enquiry_ack`, `admission_welcome`, `installment_receipt` (with PDF document header), and `fee_reminder`.
3. **Authoritative Consent Gate:** Because GenieCampus does not yet capture `whatsapp_messaging_consent`, keep WhatsApp in `mock` mode (or skip when consent is `null`/`false`) until an authoritative opt-in field is available.

## 4. Outstanding GenieCampus Dependencies
1. **TEST Service Deployment:** Confirmation that PR #22 (`feature/n8n-admission-integration`) is merged/deployed to the isolated GenieCampus TEST environment.
2. **Read-Only Credentials:** Provision `N8N_READONLY_API_KEY` (`GENIECAMPUS_READONLY_API_KEY`) and `N8N_WEBHOOK_SECRET` (`GENIECAMPUS_WEBHOOK_SECRET`).
3. **Staff Payment Ledger Hook:** Wire GenieCampus's existing staff payment workflow to `integration_record_confirmed_payment(...)` so `payment.installment_received` and `payment.full_payment_completed` emit in TEST.
4. **Consent & Activation Semantics:** Confirm `whatsapp_messaging_consent` field population and `must_reset_password` activation semantics.

## 5. Rollback Procedure
If a future integration change breaks the system:
1. Restore source code to the Git checkpoint (`git checkout <checkpoint-commit>` or `git reset --hard <checkpoint-commit>`).
2. Restore PostgreSQL from `backups/db/intellekt_admissions_20261201_204354.sql`:
   ```bash
   docker exec -i intellekt_postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < backups/db/intellekt_admissions_20261201_204354.sql
   ```
3. Re-import and publish the backed-up n8n workflows from `backups/workflows/20261201_204354/` into `intellekt_n8n` (port `5679`).
4. Rebuild and restart containers: `docker compose up -d --build`.

---

## 6. Official Meta WhatsApp Business Cloud API Integration (Prepared)
- **Adapter & Outbox:** [`backend/integrations/whatsapp.py`](../backend/integrations/whatsapp.py) + [`011_whatsapp_cloud_api.sql`](../database/migrations/011_whatsapp_cloud_api.sql) (`whatsapp_consent_records`, `whatsapp_outbox`, `whatsapp_webhook_events`).
- **Safety Gates:** `WHATSAPP_MODE=mock`, `WHATSAPP_SEND_ENABLED=false`, `WHATSAPP_TEST_RECIPIENTS` allowlist, explicit consent verification (`skipped_no_authoritative_consent`), and `idempotency_key` duplicate prevention.
- **Meta Webhooks:** `GET /webhooks/whatsapp` (challenge verification) and `POST /webhooks/whatsapp` (`X-Hub-Signature-256` HMAC-SHA256 verification, `api_accepted` → `delivered` → `read` / `failed` updates, and inbound `STOP` opt-out).
- **Templates (`templates/whatsapp/templates.json`):** 8 `UTILITY` templates (`enquiry_ack`, `enquiry_followup`, `admission_welcome`, `class_group_invitation`, `installment_receipt`, `fee_reminder`, `overdue_payment_reminder`, `full_payment_confirmation`) marked `pending_meta_submission`.
