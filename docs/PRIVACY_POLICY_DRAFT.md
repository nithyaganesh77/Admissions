# Privacy Policy Draft — Intellekt Academy

> **Status:** Draft pending Intellekt Academy legal & management approval prior to publishing at `https://intellektgenie.com/privacy-policy`.  
> **Note:** Items marked `[ACADEMY CONFIRMATION REQUIRED]` must be verified and filled in by an authorized representative before publication. Do not deploy to `intellektgenie.com` without explicit authorization.

---

**Effective Date:** `[ACADEMY CONFIRMATION REQUIRED — Publication Date]`  
**Data Fiduciary / Entity:** Intellekt Academy (`[ACADEMY CONFIRMATION REQUIRED — Legal Entity / Registration Name]`)  
**Registered Address:** `[ACADEMY CONFIRMATION REQUIRED — Physical Address]`  
**Website:** https://intellektgenie.com  
**Privacy Policy URL:** https://intellektgenie.com/privacy-policy  
**Grievance / Privacy Contact Email:** intellektacademy2022@gmail.com (`[ACADEMY CONFIRMATION REQUIRED — Confirm Designated Grievance Officer & Phone]`)

---

## 1. Overview & Applicable Law
This Privacy Policy explains how **Intellekt Academy** ("the Academy", "we", "our") collects, processes, stores, and protects personal data of students and parents/guardians when operating our admission, fee tracking, document generation, and parent communication automation systems.

This policy is structured in alignment with the **Digital Personal Data Protection Act, 2023 (DPDP Act, 2023)** of India and the **Google API Services User Data Policy** (Limited Use requirements).

---

## 2. Personal Information Collected
Only the minimum necessary information is processed after a confirmed fee payment (`fees.fee_paid > 0`):
- **Student Details:** Student name, admission/roll number (`roll_no`), board, class/grade, enrolled subjects, academic year/batch, optional student phone number.
- **Parent / Guardian Details:** Parent/guardian name, primary mobile number (normalized to `+91` format).
- **Fee & Document Records:** Total agreed fee, cumulative fee paid, newly detected payment amount, pending balance, next due date, DocuMind document number, document ID, and PDF download reference.
- **Synchronization Metadata:** Google Contacts `resource_name` and sync status; WhatsApp group invitation delivery status and consent record.

We do **not** collect or store bank passwords, UPI PINs, card numbers, or unrelated personal files.

---

## 3. Purpose of Processing
Personal data is processed strictly for:
1. **Admission & Fee Management:** Displaying paid students, fee balances, and due dates in the internal staff dashboard.
2. **Financial Document Generation (DocuMind AI):** Generating downloadable payment acknowledgements (and, when approved, official fee receipts).
3. **Staff Contact Synchronization (Google Contacts):** Saving formatted parent/student contact entries (`StudentName Board ClassSubject Batch`) in the Academy's authorized Google account for official communication.
4. **Class Batch Onboarding (Meta WhatsApp Cloud API):** Sending a single authorized class WhatsApp group invitation link after payment confirmation and explicit consent.

---

## 4. Children's Personal Information & Parental Consent (DPDP Act, 2023 Section 9)
Because enrolled students may be minors (under 18 years of age):
- Processing of student personal data and parent contact details requires **verifiable consent of a parent or lawful guardian** prior to non-essential external communications (such as WhatsApp group invitations).
- We do **not** engage in behavioral tracking, targeted advertising, or profiling of children.
- WhatsApp invitations are **blocked by default** unless explicit, auditable parental/guardian consent is recorded.

---

## 5. Third-Party Service Providers (Sub-Processors)
To deliver the services above, limited data is processed via:
1. **GenieCampus (Railway PostgreSQL):** Authoritative student & fee database accessed strictly in **read-only** mode.
2. **DocuMind AI:** Hosted at `https://documind.kizuna2026.workers.dev` / `https://automation-website-pyp9.onrender.com` for tenant-isolated A4 PDF generation and PostgreSQL BYTEA storage.
3. **Google People API (Google Contacts):** Connected via OAuth 2.0 (`https://www.googleapis.com/auth/contacts` scope only) under the Academy's authorized Google account. Does not access Gmail, Drive, or Calendar. Adheres strictly to Google API Services User Data Policy Limited Use rules.
4. **Meta WhatsApp Business Cloud API:** Official Meta Cloud API for sending the approved `class_group_invitation` template when authorized.

We do **not** sell, rent, or trade student or parent data to third parties.

---

## 6. Data Storage & Security Measures
- **Transport & Storage:** HTTPS/TLS encryption for external API calls; PostgreSQL storage with tenant isolation and BYTEA PDF persistence.
- **Access Control:** Role-Based Access Control (`admin`, `counselor`, `accountant`) with JWT session expiration, bcrypt password hashing, and authenticated PDF downloads.
- **Data Minimization & Masking:** Phone numbers are masked in logs and list views (`+91******XXXX`); API keys, tokens, and database credentials are stored only in server environment variables and excluded from source code and UI.

---

## 7. Data Retention & Deletion Procedures
- **Retention Period:** `[ACADEMY CONFIRMATION REQUIRED — Specify exact retention period in years after student graduation/withdrawal, e.g., per Indian accounting/educational recordkeeping rules]`.
- **Deletion & Correction Rights:** Parents/guardians or authorized staff may request correction or deletion of contact records and personal data at any time via `intellektacademy2022@gmail.com`.
- **Authorized Contact Deletion:** Administrators can execute authorized deletion of synced Google Contacts (`DELETE /api/v1/contacts/{ia_number}`), and Google account OAuth access can be revoked anytime at `https://myaccount.google.com/permissions`.

---

## 8. Consent Management & Withdrawal
- Parents/guardians may withdraw WhatsApp messaging or contact-sync consent at any time by contacting the Academy at `intellektacademy2022@gmail.com`.
- Upon withdrawal, no further automated WhatsApp invitations are sent and authorized contact/record deletion is performed as requested.
