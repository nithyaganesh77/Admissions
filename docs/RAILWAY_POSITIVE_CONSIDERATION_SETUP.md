# Railway Deployment Preparation — Project `positive-consideration`

Target Railway Project: **`positive-consideration`**  
Target Services: **`Admissions`** (from `nithyaganesh77/Admissions`, branch `main`, root `railway.toml` / `Dockerfile`) and **`Postgres`** (Managed PostgreSQL).

---

## 1. Required Environment Variables for `Admissions`
Generate a ready-to-paste gitignored file locally without exposing secrets in terminal/chat:
```powershell
python scripts\generate_railway_env.py
```
This creates `backups\railway_cutover\admissions_railway.env` with:
- **Database**: `DATABASE_URL=${{Postgres.DATABASE_URL}}` (private Railway networking; GenieCampus read-only DB variables `GENIECAMPUS_READONLY_DB_*` remain untouched and read-only).
- **Dashboard & CORS**: `STATIC_DASHBOARD_DIR=/app/static_dashboard`, `CORS_ALLOWED_ORIGINS=https://<your-admissions-domain>.up.railway.app`.
- **Safety Gates (All Kept Disabled Initially)**:
  - `ENABLE_EMBEDDED_WORKER=false`
  - `ENABLE_IN_PROCESS_SYNC=false`
  - `GENIECAMPUS_PAYMENT_SYNC_ENABLED=false`
  - `GENIECAMPUS_READONLY_SYNC_ENABLED=false`
  - `GENIECAMPUS_WEBHOOK_ENABLED=false`
  - `DOCUMIND_MODE=mock`
  - `DOCUMIND_ACADEMY_MOCK_MODE=true`
  - `DOCUMIND_PRODUCTION_ACK_ENABLED=false`
  - `GOOGLE_CONTACTS_MODE=mock`
  - `GOOGLE_CONTACTS_PRODUCTION_ENABLED=false`
  - `WHATSAPP_MODE=remote_test`
  - `WHATSAPP_SEND_ENABLED=false`
- **Credentials Preserved in `admissions_railway.env`**:
  - Auth & API: `BACKEND_API_KEY`, `JWT_SECRET_KEY`, `WEBHOOK_SECRET`, `ADMIN_USERNAME`, `STAFF_USERNAME`
  - Read-Only GenieCampus DB: `GENIECAMPUS_READONLY_DB_HOST`, `PORT`, `NAME`, `USER`, `PASSWORD`, `SSLMODE`
  - DocuMind: `DOCUMIND_API_BASE_URL`, `DOCUMIND_ACADEMY_API_KEY`
  - Google Contacts & Sheets: `GOOGLE_CONTACTS_CLIENT_ID`, `GOOGLE_CONTACTS_CLIENT_SECRET`, `GOOGLE_CONTACTS_REFRESH_TOKEN`, `GOOGLE_SHEETS_MODE`, `GOOGLE_APPS_SCRIPT_URL`, `GOOGLE_APPS_SCRIPT_SECRET`, `GOOGLE_SHEETS_SPREADSHEET_ID`
  - WhatsApp Cloud API: `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_BUSINESS_ACCOUNT_ID`, `WHATSAPP_WEBHOOK_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_TEST_RECIPIENTS`

---

## 2. Exact Next Steps for Database Migration (When Ready)
1. **Ensure Docker Desktop is running** locally so `intellekt_postgres` is accessible.
2. **In Railway (`positive-consideration` → `Postgres`)**:
   - Temporarily copy **`DATABASE_PUBLIC_URL`** from the `Postgres` → **Connect** tab.
3. **Run the migration script** from `D:\git\admissions`:
   ```powershell
   $env:RAILWAY_DATABASE_PUBLIC_URL = "<paste Postgres.DATABASE_PUBLIC_URL>"
   .\scripts\railway_migrate_db.ps1
   ```
   This script automatically:
   - Stops local `intellekt_app` (`docker compose stop app`) so no competing worker runs.
   - Prints local row counts (`132` historical baselines, `group_directory`, `students`, `payments`, `whatsapp_consent_records`, `automation_jobs`, `payment_first_sync_state`, `webhook_idempotency`).
   - Creates a portable `pg_dump --no-owner --no-privileges --clean --if-exists` under `backups\railway_cutover\`.
   - Restores into Railway `Postgres` and prints matching row counts to confirm zero data loss.
4. **Disable Public Networking** on the Railway `Postgres` service immediately after verifying row counts.
5. **Configure `Admissions` Variables** in Railway using `backups\railway_cutover\admissions_railway.env` (updating `CORS_ALLOWED_ORIGINS` to the generated `Admissions` HTTPS domain), keeping all automation/DocuMind/Google Contacts/WhatsApp flags disabled until you authorize activation.
