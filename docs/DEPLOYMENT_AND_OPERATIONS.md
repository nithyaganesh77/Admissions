# Deployment, Integration & Operations Guide

## 1. Local Installation
```bash
cp .env.example .env
# Edit .env with strong secrets
docker compose up -d --build
```
Services:
- **FastAPI Backend:** `http://localhost:8000/docs`
- **n8n Orchestrator:** `http://localhost:5678`
- **Streamlit Dashboard:** `http://localhost:8501`
- **PostgreSQL:** `127.0.0.1:5432`

## 2. Importing n8n Workflows
1. Open `http://localhost:5678` and sign in with `N8N_BASIC_AUTH_USER` / `N8N_BASIC_AUTH_PASSWORD`.
2. Create a **Postgres** credential named `Intellekt Postgres` pointing to host `postgres`, port `5432`, db `intellekt_admissions`.
3. Import all 10 files from `n8n/workflows/01_*.json` through `10_*.json`.
4. Set environment variables (`BACKEND_INTERNAL_URL=http://backend:8000`, `BACKEND_API_KEY`) in n8n or Docker Compose.
5. Activate workflows `01`, `03`, `07`, `08`, `09`, `10`.

## 3. External Service Setup & Pending Credentials
- **Google Sheets:** Create a Google Cloud Service Account, enable Google Sheets API, share the spreadsheet with the service account email, place the JSON key at `./credentials/google-service-account.json`, set `GOOGLE_SHEETS_MODE=live` and `GOOGLE_SHEETS_SPREADSHEET_ID`.
- **WhatsApp Business Cloud API:** Create a Meta Developer App, configure WhatsApp Cloud API, submit the templates in `templates/whatsapp/templates.json` for approval, and set `WHATSAPP_MODE=live`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN`.
  - *Note:* Official Cloud API does not allow force-adding participants to groups; the system sends the `Group_Invite_Link` from `group_directory`.
  - *Warning:* Unofficial gateways (Evolution API / WAHA) are disabled (`ENABLE_UNOFFICIAL_WA=false`) because they violate WhatsApp Terms of Service and carry account ban risks.
- **GenieCampus:** Closed institutional ERP without public API docs. Request API/webhook access from `info@geniecampus.com`, then set `GENIECAMPUS_MODE=live`, `GENIECAMPUS_BASE_URL`, `GENIECAMPUS_API_KEY`.
- **GimBooks:** No open public REST API docs. Request enterprise API access from `contact@gimbooks.com`, or set `GIMBOOKS_MODE=billing_queue` to use the built-in `Billing_Queue` manual operator workflow.

## 4. Backup & Recovery
Run `./scripts/backup_db.sh` (or schedule via cron) to create compressed PostgreSQL dumps in `./backups/`.

## 5. Production Deployment & Estimated Operating Costs
- **Free/Low-Cost Self-Hosted Stack:** Single VPS (2 vCPU, 4 GB RAM — e.g., Hetzner/DigitalOcean ~\$12–\$20/month or Oracle Cloud Always Free ARM VM at \$0/month) + Cloudflare Tunnel (free HTTPS) + PostgreSQL + n8n + FastAPI + Streamlit.
- **Google Sheets API:** Free (within standard quota).
- **WhatsApp Business Cloud API:** Meta charges per-conversation/template message in India (utility templates ~INR 0.12–0.35 per message; service conversations within 24h customer window are free).
