# Google Contacts Privacy & Data Flow Technical Report

**Project:** Intellekt Academy Admissions & Onboarding Automation  
**Prepared For:** Website Software Team (`review/academy-contacts-privacy-policy`) & Intellekt Academy  
**Privacy Contact:** intellektacademy2022@gmail.com  
**Current Integration Mode:** `GOOGLE_CONTACTS_MODE=mock` (unchanged; live API verified only via isolated test)

---

## 1. Exact Contact Fields Accessed and Saved

- **OAuth 2.0 Scope Requested (`scripts/authorize_google_contacts.py`):**
  - `https://www.googleapis.com/auth/contacts` only.
  - No Gmail, Google Drive, Google Calendar, or `profile` scopes are requested.
- **Fields Sent to Google People API (`people:createContact`):**
  - `names`: `[{"givenName": clean_name}]` — sanitized student/contact name (`sanitize_text(name) or "Intellekt Enquiry"`).
  - `phoneNumbers`: `[{"value": norm_phone, "type": "mobile"}]` — normalized `+91XXXXXXXXXX` parent mobile number.
- **Fields Read from Google People API:**
  - Duplicate check (`people:searchContacts`): `query=norm_phone`, `readMask="names,phoneNumbers"`.
  - Direct verification (`GET /v1/people/{resourceName}`): `personFields="names,phoneNumbers"`.
- **No other Google Contacts fields** (such as email addresses, home addresses, notes, photos, or organization metadata) are read or written.

---

## 2. Synchronization Direction

- **One-way synchronization** from the Intellekt Academy backend to Google Contacts (with a read-only `people:searchContacts` lookup immediately prior to creation for duplicate detection).
- Edits or deletions made directly in Google Contacts or on a mobile device are **not** synchronized back to PostgreSQL or GenieCampus.
- GenieCampus remains read-only downstream (`GENIECAMPUS_MODE=mock`); no writes are sent back to GenieCampus.

---

## 3. Phone Number Normalization

Implemented in `normalize_indian_phone()` (`backend/api/security.py`):
1. Strips all non-digit characters (`\D`).
2. Removes a leading `91` if 12 digits, or a leading `0` if 11 digits.
3. Prepends `+91` and validates against `^\+91[6-9]\d{9}$`.
4. Rejects invalid numbers with `ValueError` (HTTP `422` on `/api/v1/enquiries`).

---

## 4. Duplicate Contact Detection

`GoogleContactsClient.sync_contact()` enforces a two-layer duplicate check:
1. **Local Database Check:** Queries `google_contacts_sync` (`WHERE phone = %s LIMIT 1`). If a row exists, it updates `enquiries.contact_saved_status = 'Already Exists'` (when `enquiry_id` is supplied) and returns immediately without calling Google People API.
2. **Google People API Check (`google_people_api` mode):** Calls `GET https://people.googleapis.com/v1/people:searchContacts` with `query=norm_phone`.
   - If a match is found, it records the existing `resourceName` and returns `"Already Exists (Google Contacts)"` without creating a duplicate.
   - Only when no match is returned does it call `POST https://people.googleapis.com/v1/people:createContact`.

*(Note: `enquiries` uses sibling-safe deduplication on `(parent_phone, LOWER(student_name))`, whereas `google_contacts_sync` uses `phone` as `PRIMARY KEY` so a parent's phone number is saved once in Google Contacts.)*

---

## 5. Existing Contacts Modification & Deletion Behavior

- Existing Google Contacts are **never modified or deleted** by `GoogleContactsClient`.
- Only `people:searchContacts` (read) and `people:createContact` (create when absent) are implemented.

---

## 6. OAuth Token Storage and Refresh Behavior

- **Authorization (`scripts/authorize_google_contacts.py`):**
  - Uses Desktop OAuth 2.0 loopback redirect with `access_type=offline` and `prompt=consent select_account`.
  - Saves `GOOGLE_CONTACTS_CLIENT_ID`, `GOOGLE_CONTACTS_CLIENT_SECRET`, and `GOOGLE_CONTACTS_REFRESH_TOKEN` to `.env` (excluded from Git).
- **Runtime Refresh (`GoogleContactsClient._get_access_token()`):**
  - Uses `GOOGLE_CONTACTS_TOKEN` if explicitly configured; otherwise exchanges `refresh_token` at `https://oauth2.googleapis.com/token` (`grant_type=refresh_token`) over HTTPS.
  - Access tokens are held **in memory only** for the request and are not persisted to PostgreSQL.

---

## 7. Local PostgreSQL Database Storage

- **`google_contacts_sync` table** (`database/migrations/012_simplified_workflow_contacts_and_group_invites.sql`):
  - `phone` (`TEXT PRIMARY KEY`)
  - `contact_name` (`TEXT NOT NULL`)
  - `resource_name` (`TEXT`)
  - `sync_status` (`TEXT NOT NULL DEFAULT 'Saved'`)
  - `synced_at` (`TIMESTAMPTZ NOT NULL DEFAULT NOW()`)
- **`enquiries` table columns added for sync tracking:**
  - `contact_saved_status` (`TEXT DEFAULT 'Pending'`)
  - `contact_saved_at` (`TIMESTAMPTZ`)

---

## 8. Google Sheets and n8n Data Handling

- **n8n Workflow (`01_enquiry_and_followup.json`):**
  - Receives enquiry webhooks, normalizes input, and calls `POST /api/v1/enquiries` with `X-API-Key` (`$env.BACKEND_API_KEY`).
  - `POST /api/v1/enquiries` saves the enquiry in PostgreSQL and triggers `GoogleContactsClient.sync_contact()` with `student_name` and `parent_phone`.
  - The workflow also calls `POST /api/v1/sheets/sync` to synchronize the `Enquiries` tab in Google Sheets.
  - No hardcoded secrets or credentials exist in the workflow JSON; it references `$env.BACKEND_API_KEY` and `$env.BACKEND_INTERNAL_URL`.
- **GenieCampus Webhook Service (`backend/services/geniecampus_webhook_service.py`):**
  - On `enquiry.created`, writes to PostgreSQL, syncs the `Enquiries` tab in Google Sheets, and calls `GoogleContactsClient().sync_contact()`.

---

## 9. Actual Access Controls and Security Measures

- **Endpoint Authentication:**
  - `POST /api/v1/enquiries`: Protected by `require_api_key` (`X-API-Key` validated with `hmac.compare_digest`).
  - `POST /api/v1/contacts/sync`: Protected by `require_api_key_or_user` (`X-API-Key` or HS256 JWT Bearer token).
- **Input Sanitization & PII Masking (`backend/api/security.py`):**
  - `sanitize_text()` strips HTML tags and escapes special characters.
  - `mask_phone()` masks phone numbers in API responses/logs (e.g., `+91******0099`).
  - `mask_pii_payload()` redacts secret keys (`password`, `token`, `api_key`, `secret`, `activation_url`) and masks phone/email fields in webhook/error logs.
- **Repository & Secret Hygiene (`.gitignore`):**
  - `.env`, `credentials/`, `client_secret*.json`, `backups/`, `*.sql`, `*.key`, `*.pem` are excluded from Git.
- **Safe Default Mode:**
  - `GOOGLE_CONTACTS_MODE=mock` and `WHATSAPP_SEND_ENABLED=false` remain active in `.env` and `config.py`.

---

## 10. Existing Retention and Deletion Behavior

- **No automated retention expiry or automated deletion schedule** is currently implemented for `enquiries`, `google_contacts_sync`, or Google Contacts entries.
- Deletion or correction of stored contact records currently requires manual administrative action in PostgreSQL and Google Contacts.

---

## 11. Missing Privacy Controls Requiring Academy Approval

The following controls are **not yet implemented** and require academy approval before any production rollout:
1. **Automated Retention & Purge Policy:** Defining retention periods and implementing scheduled cleanup for `enquiries` and `google_contacts_sync`.
2. **Deletion / Erasure Endpoint:** An administrative workflow/endpoint to delete a contact from both PostgreSQL (`google_contacts_sync`) and Google Contacts (`people:deleteContact`) upon parent/student request.
3. **Column-Level Encryption Assessment:** Deciding whether `phone` and `contact_name` in `google_contacts_sync` require application-level encryption beyond PostgreSQL/host disk security.
4. **Policy Publication & OAuth Consent Screen Completion:** Academy approval of `PRIVACY_POLICY_DRAFT.md`, publishing at `https://intellektgenie.com/privacy-policy`, and linking from `https://intellektgenie.com/`.

---

## 12. Actual Google Contacts Live Test Results (Isolated Test)

An isolated live test was executed against the authorized academy Google account using a reserved fictional test number (`+919000000099`) and contact name (`Intellekt Academy Test Contact`), while keeping `.env` at `GOOGLE_CONTACTS_MODE=mock` and `WHATSAPP_SEND_ENABLED=False`:

1. **API Authentication:** Passed (`HTTP 200`, `https://www.googleapis.com/auth/contacts` scope verified via refresh token exchange).
2. **Create Dummy Contact:** Passed (`status: Saved to Google Contacts`, `resource_name: people/c8011323727783843956`, `masked_phone: +91******0099`).
3. **Retrieve Created Contact:** Passed (`GET /v1/people/c8011323727783843956?personFields=names,phoneNumbers` returned `HTTP 200` with `['Intellekt Academy Test Contact']` and `['+919000000099']`).
4. **Duplicate Contact Prevention:** Passed (repeating `sync_contact` returned `status: Already Exists` with `resource_name: people/c8011323727783843956`).
5. **Single Contact Confirmation:** Passed (`people:searchContacts` for `+919000000099` returned `count = 1`, `people/c8011323727783843956`).
