# Intellekt Academy — Production Activation & Engineering Handoff

## 1. Current Safety Configuration (Active)
The running system preserves all safety restrictions:
- `GENIECAMPUS_PAYMENT_SYNC_ENABLED=true` (60s read-only Railway poll)
- `GENIECAMPUS_PAYMENT_TEST_ONLY=true` (`GENIECAMPUS_PAYMENT_ALLOWED_ROLL_NOS=IA-TEST-PF-E2E,IA100,IA1009`)
- `GENIECAMPUS_READONLY_SYNC_ENABLED=false` (legacy enquiry polling permanently disabled)
- `DOCUMIND_ACADEMY_MOCK_MODE=true` (mock receipts clearly marked `NOT AN OFFICIAL RECEIPT`)
- `WHATSAPP_SEND_ENABLED=false` (`WHATSAPP_MODE=mock`)

## 2. Exact Blockers Requiring External Action

### A. GenieCampus Software Team (Railway Source Database)
1. **Missing initial `fee_payments` rows (`IA100` & `IA1009`):**
   - Verified on Railway: `fees` has `(id=192, roll_no='IA100', total_fee=10000, fee_paid=10)` and `(id=193, roll_no='IA1009', total_fee=10000, fee_paid=100)`, while `fee_payments` has `0` rows for `fee_id IN (192, 193)` (`COUNT(*)=1` total).
   - **Required Fix:** Inside the same DB transaction whenever `fees.fee_paid > 0` is inserted or updated during admission/fee recording, insert the authoritative `fee_payments` row (`fee_id`, `roll_no`, `amount_paid`, `total_paid`, `balance`, `payment_date`, `next_due`, `created_at`).
   - Once GenieCampus backfills/inserts the `fee_payments` rows, `payment_first_sync_service.py` will automatically reconcile them on the next 60s poll without double-counting `paid_amount`.

2. **Missing WhatsApp Consent Source:**
   - Verified on Railway: `0` consent/opt-in columns exist across all `public` tables (`students`, `fees`, `enquiries`, `enquiry_admission_drafts`).
   - **Required Fix:** Add `whatsapp_consent BOOLEAN NOT NULL DEFAULT FALSE` and `whatsapp_consent_at TIMESTAMPTZ` to `public.students` (and capture explicit parent opt-in during admission). Never assume consent.

### B. Academy & Accounting Approvals
1. **DocuMind Production Invoicing:** Accounting & academy sign-off required before setting `DOCUMIND_ACADEMY_MOCK_MODE=false` and `DOCUMIND_MODE=live`.
2. **Data-Handling & Privacy Policy:** Approve `docs/PRIVACY_POLICY_DRAFT.md` and `docs/GOOGLE_CONTACTS_PRIVACY_DATA_FLOW.md` for student/parent data handling and Google Contacts retention/deletion (`DELETE /api/v1/contacts/{ia_number}` is available for Admin-authorized deletion).
3. **Meta WhatsApp Cloud API:** Provide `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_VERIFY_TOKEN`, and Meta-approved `class_group_invitation` template; configure exact active group links in Dashboard **Settings → WhatsApp Batch Group Directory** before setting `WHATSAPP_MODE=remote_test` / `live` and `WHATSAPP_SEND_ENABLED=true`.

## 3. Production Activation Sequence (Only After All Approvals)
1. Take a fresh `pg_dump` backup (`intellekt_postgres`) and n8n workflow export.
2. Verify `backups/` and `payment_first_sync_state` baseline are preserved (do not reset cursor; pending payments will be picked up automatically).
3. Update `.env` using `.env.production.example` as reference:
   - Set `GENIECAMPUS_PAYMENT_TEST_ONLY=false` (only after GenieCampus `fee_payments` fix is deployed).
   - Set `DOCUMIND_ACADEMY_MOCK_MODE=false` (only after accounting approval).
   - Set `WHATSAPP_MODE=live` and `WHATSAPP_SEND_ENABLED=true` (only after Meta template, consent source, and group links are verified).
4. Run `docker compose up -d --build backend dashboard` and verify `pytest -v` and `GET /health`.
