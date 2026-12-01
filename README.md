# Intellekt Academy — Admission & Onboarding Automation

Production-ready, self-hosted admission, fee ledger, receipting, Google Sheets sync, and onboarding automation system built with **exactly 2 consolidated n8n workflows**, **FastAPI**, **PostgreSQL 16**, **Docker Compose**, and **React (Vite + TypeScript + Tailwind CSS)**.

## Consolidated n8n Workflows (Port `5679`)
1. [`01_enquiry_and_followup.json`](n8n/workflows/01_enquiry_and_followup.json) — Walk-in, Call, WhatsApp, GenieCampus Enquiry Webhook, Status Update, Daily 10AM IST Follow-Up Reminders, Sibling-Safe Dedup, Google Sheets `Enquiries` Sync.
2. [`02_admission_payment_onboarding.json`](n8n/workflows/02_admission_payment_onboarding.json) — Admission & Payment Confirmation, Transaction-Safe IA Number, Hosted DocuMind AI Receipts (`remote_test`), Billing Queue Recovery, Google Sheets `Master_Admissions` & `Payment_History` Sync, WhatsApp Onboarding (`mock`), Daily 9AM IST Fee Reminders.

## Active Integration Modes (Stable Checkpoint)
- **DocuMind AI:** `DOCUMIND_MODE=remote_test` (`https://automation-website-pyp9.onrender.com`, `DOCUMIND_ACADEMY_MOCK_MODE=true`)
- **Google Sheets:** `GOOGLE_SHEETS_MODE=apps_script_test` (Apps Script `Code.gs` Version `3.0`, all 6 tabs verified)
- **GenieCampus:** `GENIECAMPUS_MODE=mock` (`GENIECAMPUS_WEBHOOK_ENABLED=false`, strictly read-only downstream adapter & webhook inbox ready)
- **WhatsApp Business API:** `WHATSAPP_MODE=mock` (consent-enforced)

## Quick Start
```bash
cp .env.example .env
docker compose up -d --build
docker exec -e PYTHONPATH=/app intellekt_backend pytest -v tests/test_admissions_e2e.py
```

## Local Application URLs
- **React Admin & Live Demo Dashboard:** http://localhost:8501
- **FastAPI Backend & Swagger Docs:** http://localhost:8000 / http://localhost:8000/docs
- **Backend Health Check:** http://localhost:8000/health
- **Intellekt n8n Orchestrator:** http://localhost:5679 (unrelated n8n on port `5678` is untouched)

## Documentation
- [Final Verification Report](docs/FINAL_VERIFICATION_REPORT.md)
- [External Integration Guide](docs/INTEGRATION_GUIDE.md)
- [GenieCampus Read-Only Integration](docs/GENIECAMPUS_READONLY_INTEGRATION.md)
- [Architecture & Workflow Diagrams](docs/ARCHITECTURE.md)
- [Deployment & Operations](docs/DEPLOYMENT_AND_OPERATIONS.md)
- [Security Checklist](docs/SECURITY_CHECKLIST.md)
