# Intellekt Academy — Admin & Staff User Guide

Welcome to the **Intellekt Academy Admissions & Onboarding Console** (`http://localhost:8501`).  
You do **not** need any technical knowledge of workflows, APIs, or databases to operate the system.

---

## 1. Signing In & Roles
- **Academy Owner / Admin (`admin` / `Admin@12345`):** Full access to overview, enquiries, admissions, students, payments, invoices, reports, Demo & Testing, and Integration Settings.
- **Admission Staff / Counselor (`counselor` / `Staff@12345`):** Access to enquiries, follow-ups, guided admission wizard, students, WhatsApp previews, and Demo Mode.
- **Accountant (`accountant` / `Accountant@12345`):** Access to payments, invoices, Billing Queue, student fee balances, and financial reports.

*(Change all default passwords before going live.)*

---

## 2. Daily Operations

### Registering a New Enquiry
1. Click **Enquiries** in the left sidebar.
2. Fill in the student name, parent name, 10-digit mobile number, and select Class, Board, and Source from the dropdowns.
3. Click **Save Enquiry**.
   - If the student is new, a follow-up is scheduled automatically and a WhatsApp acknowledgement is prepared (when consent is checked).
   - If the student already enquired earlier, the system updates their interaction history instead of creating a duplicate.
   - Siblings sharing the same parent phone number are kept as separate records.

### Confirming an Admission (6-Step Guided Wizard)
1. Click **Admissions** in the left sidebar (or click **Confirm Admission** next to an enquiry).
2. Follow the 6 steps: **Select Student → Course Details → Fee Structure → Payment → Review → Confirm Admission**.
3. After clicking **Confirm Admission**, the **Live Automation Progress Tracker** shows all 12 steps (IA number, invoice, Google Sheets, WhatsApp batch group, welcome kit, and payment reminders) with clear status badges.

### Recording Subsequent Installments
1. Click **Payments** in the left sidebar.
2. Select the student, enter the amount received and transaction reference, and click **Record Installment**.
3. The system updates the balance and prepares the receipt without creating a duplicate admission or repeating onboarding.

### Manual Invoices (Billing Queue)
If an invoice needs manual entry in GimBooks, an alert appears at the top of **Invoices**. Enter the verified GimBooks Invoice Number and PDF link and click **Save & Resume** to deliver it automatically.

---

## 3. Running a Live Demonstration
1. Open **Demo & Testing** in the left sidebar.
2. Choose **Option A: Complete Automation Demo** and click **Start Complete Demo** to run the entire safe mock flow in one click, inspect clickable service outputs, and view the **Demo Results Report**.
3. Or choose **Option B: Step-by-Step Guided Demo** to walk through each stage one click at a time.
4. Click **Reset Demo Data** (Admin only) to safely clear only demonstration records without touching real academy data.
