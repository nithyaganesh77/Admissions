# GenieCampus Read-Only Integration Guide

## 1. Architecture & Non-Modification Guarantee
Intellekt Academy Automation operates strictly as an **independent, read-only downstream integration** toward GenieCampus:
- **Authoritative Source:** GenieCampus remains the sole source of truth for student profiles, enquiries, admission status, IA numbers, payment confirmations, and account activation.
- **No Outbound Writes:** `backend/integrations/geniecampus.py` blocks all outbound `POST`, `PATCH`, `PUT`, and `DELETE` requests (`GenieCampusReadOnlyError`).
- **IA Number Preservation:** When GenieCampus sends `student_id` (e.g., `IA123`), `backend/services/admission_service.py` preserves that IA number verbatim instead of generating a replacement.
- **Verified Payment Events Only:** Payments are recorded only from verified webhook events carrying a unique `payment_id`, never inferred from aggregate `fee_paid` changes.

## 2. Implemented Components
- **Read-Only Adapter (`backend/integrations/geniecampus.py`):**
  - Supports `GENIECAMPUS_MODE=mock` (default until TEST deployment is ready) and `GENIECAMPUS_MODE=remote_readonly`.
  - Read-only `GET` methods: `verify_connection()`, `lookup_student()`, `lookup_enquiry()`, `lookup_fee_summary()`, `lookup_payment_history()`.
- **Secure Webhook Receiver (`POST /api/v1/webhooks/geniecampus`):**
  - Verifies `X-Intellekt-Signature` (`sha256=<hex>` over `timestamp + "." + rawBody` using `GENIECAMPUS_WEBHOOK_SECRET`).
  - Enforces 5-minute replay protection (`X-Intellekt-Timestamp`), sliding-window rate limiting, and durable `event_id` deduplication in `geniecampus_webhook_events` (`database/migrations/008_geniecampus_readonly_webhooks.sql`).
  - Masks PII (`mask_pii_payload`) before storing audit payloads.
- **n8n Workflows (Port `5679`, 2 workflows preserved):**
  - `01_enquiry_and_followup.json`: Added `Webhook GenieCampus Enquiry` (`/webhook/geniecampus-enquiry`) forwarding signed enquiry events to `/api/v1/webhooks/geniecampus`.
  - `02_admission_payment_onboarding.json`: Added `Webhook GenieCampus Payment` (`/webhook/geniecampus-payment`) forwarding signed payment events to `/api/v1/webhooks/geniecampus`.
- **React Dashboard (`frontend/src/pages/Overview.tsx`, `SecondaryPages.tsx`, `AdmissionsWizard.tsx`):**
  - Displays GenieCampus connection status, read-only enforcement badge, last received enquiry, last confirmed payment + IA number, DocuMind/Sheets/WhatsApp status, and failed webhook operations.
  - Disables independent admission/payment mutation controls when `GENIECAMPUS_MODE=remote_readonly`.

## 3. Requirements Still Needed from the GenieCampus Software Team
1. **Confirm TEST Deployment of PR #22:** Confirm when `feature/n8n-admission-integration` is deployed on the GenieCampus TEST service and share the `TEST` base URL.
2. **Provision a Dedicated Read-Only `X-Integration-Key`:** The draft OpenAPI spec (`server/openapi/n8n-integration.yaml`) currently defines a single `X-Integration-Key` with read+write access. Request a scoped read-only key/role before enabling `GENIECAMPUS_MODE=remote_readonly`.
3. **Provision `GENIECAMPUS_WEBHOOK_SECRET`:** Share the TEST `N8N_WEBHOOK_SECRET` and register the authorized HTTPS webhook URL once exposed.
4. **Confirm Activation Link / Account Status Delivery:** Confirm whether `student.created` or `admission.first_payment_confirmed` events will include `activation_url` / activation status if downstream WhatsApp onboarding should reference it.
