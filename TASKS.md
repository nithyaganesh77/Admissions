# Intellekt Academy – Stable Integration Checkpoint Checklist

- [x] **Hosted DocuMind AI (`remote_test`):** `POST /api/v1/integrations/academy/payments`, permanent `document_id`, backend PDF proxy (`/api/v1/receipts/documents/{document_id}/pdf`), and persistent `billing_queue` recovery (`retry_count`, `last_error`, `next_retry_at`, credential pause on `401`/`403`).
- [x] **Google Apps Script v3.0 (`apps_script_test`):** Authenticated `ping` (`version: "3.0"`), `schema` sync, and create + duplicate-safe `upsert` verified across all 6 tabs (`Master_Admissions`, `Enquiries`, `Payment_History`, `Group_Directory`, `Billing_Queue`, `Automation_Logs`).
- [x] **n8n Workflows (Port `5679`):** Exactly 2 active workflows (`1ZtowR4VLv1ekWAq|01_enquiry_and_followup`, `rV5elWsF5Q1IREMN|02_admission_payment_onboarding`), 3-installment lifecycle (`IA-2026-0142`) verified end-to-end with 3 hosted DocuMind PDFs and zero balance.
- [x] **GenieCampus Read-Only Preparation (`mock`):** Revised PR #22 event contract, `POST /webhooks/geniecampus` HMAC-SHA256 + 300s replay protection + `event_id` inbox + conflict `409` + snapshot/reconciliation tables (`008`, `009`), and strict read-only adapter (`GenieCampusReadOnlyError`).
- [x] **Automated Tests:** `pytest` (`8/8` passed) and Playwright E2E (`7/7` passed on desktop & mobile).
- [x] **Backups & Git Checkpoint:** n8n workflows and PostgreSQL dump backed up in `backups/` (excluded from Git), `.env`/secrets excluded from Git, local Git checkpoint committed.
- [ ] **Pending External Milestones:** GenieCampus TEST deployment & scoped read-only credentials; WhatsApp Business Cloud API TEST credentials & approved templates.
