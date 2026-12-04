# Privacy Policy Draft — Intellekt Academy Contacts Automation

> **Status:** Draft pending Intellekt Academy approval prior to publishing at `https://intellektgenie.com/privacy-policy`.

---

## 1. Homepage Description & Link Snippet (for `https://intellektgenie.com/`)

Add the following section/notice and link to the application homepage (`https://intellektgenie.com/`):

> **Intellekt Academy Contacts Automation**
>
> Intellekt Academy uses an internal Contacts Automation integration to synchronize verified student and parent enquiry contact details (name and phone number) into the academy's authorized Google Contacts account via the Google People API, with automatic duplicate detection so staff can communicate with parents and students reliably.
>
> View our [Privacy Policy](https://intellektgenie.com/privacy-policy) for full details on how Google user data and contact information are accessed, used, stored, and protected.

---

## 2. Full Privacy Policy (for `https://intellektgenie.com/privacy-policy`)

**Effective Date:** December 2, 2026  
**Entity:** Intellekt Genie Pvt Ltd / Intellekt Academy  
**Website:** https://intellektgenie.com  
**Privacy Policy URL:** https://intellektgenie.com/privacy-policy  
**Contact Email:** intellektacademy2022@gmail.com

### 1. Overview
This Privacy Policy explains how **Intellekt Academy** ("we", "our", or "the Academy") accesses, uses, stores, and protects information when operating the **Intellekt Academy Contacts Automation** application, including data accessed through the **Google People API**.

### 2. Google People API Usage
Our application connects only to an authorized Intellekt Academy Google account using OAuth 2.0 with the minimum required scope:
- `https://www.googleapis.com/auth/contacts` — used solely to search for existing contacts and create new contact entries in the academy's authorized Google Contacts account.

We do **not** request access to Gmail, Google Drive, Google Calendar, or unrelated Google profile data.

### 3. Student and Parent Contact Information
When an enquiry or admission record is processed by authorized academy workflows, the following contact information may be processed:
- **Student or Parent Name** (sanitized display/given name)
- **Phone Number** (normalized with country code, e.g., `+91`)

No sensitive financial credentials, passwords, or unrelated personal files are sent to Google Contacts.

### 4. Contact Creation and Duplicate Detection
To prevent duplicate entries in the academy's Google Contacts:
1. The application checks its internal synchronization record (`google_contacts_sync`) for the normalized phone number.
2. When operating in live Google People API mode, the application queries `people:searchContacts` using the normalized phone number.
3. If a matching contact already exists, no duplicate contact is created.
4. Only if no matching contact exists does the application call `people:createContact` to save the contact name and mobile phone number.

### 5. Data Access, Storage, Sharing, Retention, and Deletion
- **Access:** Only authorized Intellekt Academy administrators and automated admissions workflows have access to the contact synchronization system.
- **Storage:** Contact synchronization metadata (normalized phone number, Google People API `resource_name`, and sync status) is stored in the academy's secured PostgreSQL database. OAuth client credentials and refresh tokens are stored securely in server-side environment configuration and excluded from version control.
- **Sharing:** We do **not** sell, rent, trade, or share student, parent, or Google Contacts data with third-party advertisers, data brokers, or unauthorized external parties.
- **Retention:** Contact records are retained only for as long as needed for academy admissions, parent communication, and administrative operations.
- **Deletion:** Parents, students, or authorized staff may request correction or deletion of contact records at any time by contacting the Academy. Upon verified request, the record will be removed from the academy's synchronization records and Google Contacts.

### 6. OAuth Authorization and Revocation
Access to Google Contacts is granted explicitly by an authorized Intellekt Academy Google account holder via Google's OAuth 2.0 consent flow.
- You may revoke the application's access at any time through your Google Account permissions page: [https://myaccount.google.com/permissions](https://myaccount.google.com/permissions).
- Revoking access immediately stops the application from reading or creating contacts in that Google account.

### 7. Data Security and Privacy Protections
We implement technical and organizational safeguards to protect contact and OAuth data, including:
- HTTPS/TLS encryption for all API communication with Google OAuth and Google People API endpoints.
- Least-privilege OAuth scoping (`https://www.googleapis.com/auth/contacts` only).
- Server-side storage of OAuth tokens without exposing credentials in client interfaces, logs, or source repositories.
- Phone number masking in application logs and status responses.

### 8. Compliance with Google API Services User Data Policy
Intellekt Academy Contacts Automation's use and transfer to any other app of information received from Google APIs will adhere to the **Google API Services User Data Policy**, including the **Limited Use** requirements:
- Google Contacts data is used strictly to provide and maintain the academy's contact synchronization and duplicate-prevention functionality.
- Google user data is **not** used for advertising, profiling, or training generalized AI/ML models.
- Human access to Google user data is restricted to authorized academy personnel for support, security, or legal compliance purposes.
