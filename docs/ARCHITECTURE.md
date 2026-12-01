# System Architecture — Intellekt Academy Admissions & Onboarding

## 1. Complete System Architecture
```mermaid
flowchart LR
    Sources["Walk-In / Call / WhatsApp / Web"] --> W1["n8n Workflow 1: 01_enquiry_and_followup"]
    W1 --> API["FastAPI Backend (Port 8000)"]
    API --> PG["PostgreSQL 16 (Port 5432)"]
    API --> GC["GenieCampus Adapter (Mock / Live)"]

    GCW["GenieCampus Payment Webhook"] --> W2["n8n Workflow 2: 02_admission_payment_onboarding"]
    W2 --> API
    API --> DM["DocuMind AI Adapter / Billing_Queue"]
    API --> GS["Google Sheets (6 Tabs)"]
    API --> WA["WhatsApp Business Cloud API"]

    Dash["Streamlit Admin & Demo Dashboard (Port 8501)"] --> API
```

## 2. Workflow 1: Enquiry & Follow-up Management (`01_enquiry_and_followup.json`)
```mermaid
flowchart TD
    T1["Walk-In / Call / WhatsApp Webhooks"] --> N1["Normalize +91 & Validate"]
    T2["Status Update Webhook"] --> ST["PATCH /enquiries/{id}/status"]
    T3["Daily 10AM IST Schedule / Manual Run"] --> FU["GET /enquiries/followups"]

    N1 -->|Valid| DB["POST /enquiries (Sibling-Safe Dedup + GenieCampus)"]
    N1 -->|Invalid| ERR["Inline Error Branch -> Masked Log + 422"]
    DB -->|New + Consent| WA1["WhatsApp Acknowledgement"]
    DB --> SH1["Sync Enquiries Sheet"]
    WA1 --> SH1
    FU --> MK["Mark Follow-Up Reminded (No Duplicates)"]
```

## 3. Workflow 2: Admission, Payment & Onboarding (`02_admission_payment_onboarding.json`)
```mermaid
flowchart TD
    A1["First Payment Webhook"] --> V1["Verify Converted + Paid > 0"]
    V1 -->|Valid| IA["Confirm Admission + next_ia_number()"]
    IA -->|New| INV["Generate DocuMind AI Receipt / Billing_Queue"]
    IA -->|Replay| R1["Return Existing Record (Idempotent)"]
    INV --> SH2["Sync Master_Admissions Sheet"]
    SH2 --> GRP["Lookup Group_Directory"]
    GRP --> WA2["Send Welcome + Group Invite + 24h Activation Link"]
    WA2 --> DONE["Mark Onboarding Completed"]

    A2["Installment Webhook"] --> INST["Record Installment -> Invoice -> Payment_History"]
    A3["Billing Queue Complete Webhook"] --> BQWA["Deliver Verified Invoice PDF"]
    A4["Daily 9AM IST Schedule / Manual Run"] --> REM["Fetch Due Balances -> Send Reminders -> Mark Sent"]

    V1 -->|Invalid| ERR2["Inline Error Branch -> Masked Log + 500"]
    INV -->|Failure| ERR2
```

## 4. Data Flow Diagram
```mermaid
sequenceDiagram
    participant Staff as Staff / Webhook
    participant n8n as n8n (2 Workflows)
    participant API as FastAPI Backend
    participant PG as PostgreSQL 16
    participant Ext as Mock/Live Adapters

    Staff->>n8n: Enquiry (Walk-in / Call / WhatsApp)
    n8n->>API: POST /api/v1/enquiries
    API->>PG: Sibling-safe lookup (parent_phone + student_name)
    API->>Ext: GenieCampus upsert + WhatsApp Ack + Sheets Upsert
    Staff->>n8n: Admission Confirmed + First Payment
    n8n->>API: POST /api/v1/admissions/confirm
    API->>PG: next_ia_number() + student + payment + 24h token
    API->>Ext: DocuMind AI Receipt + Master_Admissions + Batch Invite + PDF
```
