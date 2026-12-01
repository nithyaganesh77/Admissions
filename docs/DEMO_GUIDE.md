# Intellekt Academy — Client Demonstration Guide

## 1. Prerequisites & Startup
```bash
docker compose up -d --build
```
Verify all 4 containers are healthy:
```bash
docker compose ps
```

## 2. Local Application URLs
- **Streamlit Admin & Demo Dashboard:** http://localhost:8501
- **FastAPI Backend:** http://localhost:8000
- **FastAPI Swagger Docs:** http://localhost:8000/docs
- **Backend Health Endpoint:** http://localhost:8000/health
- **n8n Workflow Engine:** http://localhost:5679

## 3. Temporary Demo Login Credentials
- **Dashboard Admin:** `admin` / `Admin@12345`
- **Dashboard Counselor:** `counselor` / `Staff@12345`
- **n8n Basic Auth:** `n8n_admin` / `n8n_dev_pass_2026`

> **Security Note:** Change all passwords and set bcrypt `ADMIN_PASSWORD_HASH` / `STAFF_PASSWORD_HASH` in `.env` before production deployment.

## 4. Step-by-Step Live Demo (Using Dashboard "🧪 Live Demo Mode" Tab)
1. Sign in at http://localhost:8501 as `admin`.
2. Open the **🧪 Live Demo Mode** tab (confirm the `MOCK MODE ACTIVE` banner is visible).
3. **Demo 1 (Enquiry):** Click **1️⃣ Create Sample Enquiry (Walk-In)**. Verify `Test Student` appears in enquiries and `Enquiries` sheet preview.
4. **Demo 2 (Duplicate & Sibling):** Click **2️⃣ Submit Duplicate Enquiry** (updates interaction history, no duplicate) and **3️⃣ Create Sibling Enquiry** (creates separate sibling record sharing the same parent phone).
5. **Demo 3 & 4 (Admission, IA Number, Invoice, Sheets, WhatsApp):** Click **5️⃣ Confirm Admission & ₹10,000 First Payment**. Verify `IA-2026-XXXX` is generated, balance is `₹20,000`, mock GimBooks invoice is created, `Master_Admissions` is synced, and WhatsApp onboarding messages (welcome kit + Class 10 CBSE group invite link + 24h activation link) appear in the preview.
6. **Demo 5 (Subsequent Installment):** Click **6️⃣ Pay ₹10,000 Installment**. Verify cumulative paid becomes `₹20,000`, balance becomes `₹10,000`, and IA number is unchanged.
7. **Demo 6 (Fee Reminder):** Click **7️⃣ Trigger Daily Fee Reminders** to run the reminder branch.
8. **Demo 7 (Full Payment):** Click **6️⃣ Pay ₹10,000 Installment** again; balance becomes `₹0` and status becomes `Paid`.
9. **Demo 8 (Failure Recovery):** Click **8️⃣ Simulate GimBooks Failure**, then open **⚙️ Automation Monitoring** to inspect the masked error log and click **Retry Selected Execution**.
