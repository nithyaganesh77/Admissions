# Intellekt Academy — Governance & Approval Pack

> **IMPORTANT:** All approval blocks below are **UNSIGNED** and **PENDING**. Do not treat these draft documents as actual academy, accounting, or legal authorization.

---

## Document 1: DocuMind Production Document Generation Approval
- **Purpose:** Authorize live production generation of Intellekt Academy fee documents via DocuMind AI (`https://automation-website-pyp9.onrender.com`).
- **Information Processed:** Academy details, student name, roll number, class/board, subjects, academic year, agreed fee, payment amount, total paid, pending balance, due date, document number.
- **Services Involved:** Intellekt Academy Backend (`intellekt_backend`), DocuMind AI API & PostgreSQL BYTEA PDF storage.
- **Security Measures:** Scoped API key authentication (`academy:write`, `academy:read`), HTTPS/TLS, tenant isolation, authenticated PDF downloads, SHA-256 checksums, idempotency keys.
- **Responsibilities:** DocuMind AI stores and renders PDFs; Intellekt Academy verifies academy configuration (`name`, `address`, `phone`, `GSTIN` if applicable) before switching `DOCUMIND_ACADEMY_MOCK_MODE=false`.
- **Risks & Limitations:** Cumulative `fees.fee_paid` sync without bank transaction references can only support **Payment Acknowledgements**, not bank-verified official receipts.
- **Approval Conditions:** Academy confirms tenant config, numbering series (`IA-ACK-...` / `IA-RCP-...`), and signs off on switching from mock mode.
- **Authorized Representative Name:** `______________________________`
- **Signature & Approval Date:** `______________________________`  Date: `____________`

---

## Document 2: Financial Receipt Template & Accounting Approval
- **Purpose:** Approve the branded A4 Payment Acknowledgement and Official Fee Receipt templates (`docs/samples/sample_payment_acknowledgement.pdf` and `docs/samples/sample_official_receipt_template.pdf`).
- **Information Processed:** Fee totals, installment/detected payment delta, remaining balance, SAC/GST applicability (`Exempt` vs GST).
- **Services Involved:** DocuMind AI ReportLab PDF engine (`academy_pdf.py`).
- **Security Measures:** Clear separation between `PAYMENT_ACKNOWLEDGEMENT` (cumulative sync), `FEE_RECEIPT` (verified payment), and `MOCK` watermarks.
- **Responsibilities:** Accounting team confirms GST status (`is_gst_applicable`), SAC code, authorized signatory label, and when cumulative acknowledgements vs official receipts may be issued.
- **Risks & Limitations:** Issuing official tax receipts without underlying bank/payment-gateway transaction evidence may violate accounting audit controls.
- **Approval Conditions:** Accounting review of both sample A4 PDFs and confirmation of academy address/contact/signature text.
- **Authorized Representative Name:** `______________________________`
- **Signature & Approval Date:** `______________________________`  Date: `____________`

---

## Document 3: Student & Parent Personal Data Processing Approval
- **Purpose:** Authorize automated processing of paid student and parent personal data under DPDP Act, 2023.
- **Information Processed:** Student name, roll number, board, class, subjects, academic year, parent name, normalized phone number, fee balances.
- **Services Involved:** Railway PostgreSQL (read-only), local PostgreSQL (`intellekt_postgres`), Staff Dashboard (`localhost:8501`).
- **Security Measures:** RBAC (`admin`, `counselor`, `accountant`), JWT expiration, masked phones in logs, read-only Railway access, encrypted local backups.
- **Responsibilities:** Academy acts as Data Fiduciary; ensures parental notice and verifiable guardian consent for minors.
- **Risks & Limitations:** Misconfigured RBAC or shared staff logins could expose student fee records; staff must use individual role accounts.
- **Approval Conditions:** Confirmation of Data Fiduciary legal name, address, and designated Grievance Officer.
- **Authorized Representative Name:** `______________________________`
- **Signature & Approval Date:** `______________________________`  Date: `____________`

---

## Document 4: Google Contacts Synchronization Approval
- **Purpose:** Authorize automatic creation of Google Contacts (`StudentName Board ClassSubject Batch`) in the Academy's Google account after payment onboarding.
- **Information Processed:** Formatted display name, normalized `+91` phone number, local sync metadata (`google_contacts_sync`).
- **Services Involved:** Google People API (`https://www.googleapis.com/auth/contacts` scope only) via Personal OAuth 2.0.
- **Security Measures:** Duplicate check via local DB + `people:searchContacts`, never overwrites unrelated contacts, admin-only deletion endpoint (`DELETE /api/v1/contacts/{ia_number}`), OAuth token revocation support.
- **Responsibilities:** Google account owner maintains OAuth authorization and reviews synced contacts periodically.
- **Risks & Limitations:** Revoked/expired OAuth refresh tokens pause contact sync until re-authorized (`scripts/authorize_google_contacts.py`).
- **Approval Conditions:** Academy confirms real student contact creation may proceed beyond test-only allowlist.
- **Authorized Representative Name:** `______________________________`
- **Signature & Approval Date:** `______________________________`  Date: `____________`

---

## Document 5: Data Retention & Deletion Policy Approval
- **Purpose:** Establish binding retention periods and authorized deletion workflows for student records, DocuMind PDFs, Google Contacts, and backups.
- **Information Processed:** Local PostgreSQL records, DocuMind BYTEA PDFs, Google Contacts entries, SQL backup dumps.
- **Services Involved:** `intellekt_postgres`, DocuMind DB, Google Contacts, local `backups/`.
- **Security Measures:** No automatic silent deletion of historical records; admin-only `DELETE /api/v1/contacts/{ia_number}` and documented manual DB/DocuMind purge procedures.
- **Responsibilities:** Academy management specifies exact retention duration (in years) for financial vs contact data.
- **Risks & Limitations:** Financial records may have statutory retention minimums under Indian tax/education laws; contact deletion must respect those boundaries.
- **Approval Conditions:** Academy specifies exact retention periods (`[ACADEMY CONFIRMATION REQUIRED]`).
- **Authorized Representative Name:** `______________________________`
- **Signature & Approval Date:** `______________________________`  Date: `____________`

---

## Document 6: Privacy Policy Publication Approval
- **Purpose:** Approve publication of `docs/PRIVACY_POLICY_DRAFT.md` at `https://intellektgenie.com/privacy-policy`.
- **Information Processed:** Policy disclosures covering GenieCampus, DocuMind AI, Google Contacts, and WhatsApp Cloud API.
- **Services Involved:** Academy website (`intellektgenie.com` — not modified without explicit authorization).
- **Security Measures:** Accurate disclosure of scopes, limited use, parental consent, and grievance contact.
- **Responsibilities:** Academy reviews and fills all `[ACADEMY CONFIRMATION REQUIRED]` fields before authorizing website deployment.
- **Risks & Limitations:** Publishing incomplete placeholders or unverified legal claims would cause non-compliance with Google OAuth verification and DPDP Act, 2023.
- **Approval Conditions:** All `[ACADEMY CONFIRMATION REQUIRED]` fields completed and approved.
- **Authorized Representative Name:** `______________________________`
- **Signature & Approval Date:** `______________________________`  Date: `____________`

---

## Document 7: Third-Party Data Processing Assessment
- **Purpose:** Document and approve external sub-processors: Railway (GenieCampus DB), DocuMind AI (Cloudflare Workers / Render), Google People API, and Meta WhatsApp Cloud API.
- **Information Processed:** Read-only student/fee data, PDF receipt payloads, contact name/phone, WhatsApp template parameters.
- **Services Involved:** Railway, Render/Cloudflare (DocuMind), Google Cloud, Meta Platforms.
- **Security Measures:** TLS/HTTPS, scoped keys/OAuth, no ad-tech sharing, no unofficial WhatsApp scrapers.
- **Responsibilities:** Academy reviews vendor terms and confirms acceptance of cross-service hosting.
- **Risks & Limitations:** External API outages (e.g., Render cold-starts or OAuth expiry) are mitigated by `billing_queue` retries and persistent state.
- **Approval Conditions:** Management sign-off on all four sub-processors.
- **Authorized Representative Name:** `______________________________`
- **Signature & Approval Date:** `______________________________`  Date: `____________`

---

## Document 8: Production Activation Authorization
- **Purpose:** Final authorization to disable controlled test-only restrictions (`GENIECAMPUS_PAYMENT_TEST_ONLY=false`), enable live DocuMind documents (`DOCUMIND_ACADEMY_MOCK_MODE=false`), and/or enable WhatsApp sending (`WHATSAPP_SEND_ENABLED=true`).
- **Information Processed:** All live paid students in GenieCampus `students JOIN fees`.
- **Services Involved:** Full Intellekt Academy stack (`intellekt_backend`, `intellekt_dashboard`, `intellekt_postgres`, `intellekt_n8n`, DocuMind AI, Google Contacts, Meta WhatsApp Cloud API).
- **Security Measures:** Fresh pre-activation DB & n8n backup, preserved `payment_first_fee_seen` baseline, incremental rollout checklist (`docs/PRODUCTION_ACTIVATION_AND_HANDOFF.md`).
- **Responsibilities:** Academy leadership signs off on each flag independently before engineering applies `.env` changes.
- **Risks & Limitations:** WhatsApp sending must remain `false` until explicit parent consent tracking and Meta-approved `class_group_invitation` template are live.
- **Approval Conditions:** Documents 1–7 approved; fresh backup verified; WhatsApp consent & template verified (if enabling WhatsApp).
- **Authorized Representative Name:** `______________________________`
- **Signature & Approval Date:** `______________________________`  Date: `____________`
