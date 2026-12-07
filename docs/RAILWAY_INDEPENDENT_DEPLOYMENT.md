# Intellekt Academy — Independent Railway Cloud Deployment Plan

Checkpoint: `7ce5faa` (`python-automation-v1`)

## 1. Monthly Hosting Cost Estimate (Before Provisioning)
Railway bills a base plan fee (which includes usage credit) plus per-second metered compute (`$20/vCPU/mo`, `$10/GB RAM/mo`, `$0.15/GB storage/mo`, `$0.05/GB` external egress; private internal networking is free).

Based on observed local container usage (`intellekt_worker` ~48 MiB, `intellekt_backend` ~133 MiB, `intellekt_dashboard` ~13 MiB, `intellekt_webhook_proxy` ~12 MiB, `intellekt_postgres` ~31 MiB):

| Resource | Estimated Allocation / Usage | Estimated Cost / Month |
| :--- | :--- | :--- |
| Memory (all 5 services) | ~0.25–0.35 GB avg | ~$2.50 – $3.50 |
| Compute (vCPU avg) | ~0.03–0.08 avg vCPU | ~$0.60 – $1.60 |
| PostgreSQL Volume | 1–5 GB | ~$0.15 – $0.75 |
| External Egress | < 5 GB | ~$0.05 – $0.25 |
| **Total Raw Usage** | | **~$3.30 – $6.10 / mo** |

- **Railway Hobby Plan ($5/mo base, includes $5 credit)**: **~$5.00 – $6.10 / month**
- **Railway Pro Plan ($20/mo base, includes $20 credit)**: **$20.00 / month**

> Do not provision paid services until you approve the plan above.

---

## 2. Target Architecture (Separate Railway Project)
Create a **new, separate Railway project** (e.g., `intellekt-academy-automation`) independent of the existing GenieCampus Railway project and independent of `n8nlinked` on your laptop:

1. **`postgres`** (Railway Managed PostgreSQL):
   - Private networking only (`DATABASE_URL` internal). **Do not enable public TCP proxy** after migration.
2. **`backend`** (Root: `backend`, Config: `backend/railway.toml`):
   - FastAPI HTTP API, private networking only (no public domain required).
   - `ENABLE_IN_PROCESS_SYNC=false` (prevents competing sync loops).
3. **`worker`** (Root: `backend`, Config: `backend/railway.worker.toml`):
   - Dedicated Python Automation Engine (`python -m worker.main`), 60s read-only Railway `fees` polling, `automation_jobs` queue, advisory locking, backoff, and reconciliation.
4. **`dashboard`** (Root: `frontend`, Config: `frontend/railway.toml`):
   - **Public HTTPS Domain** (e.g., `https://<dashboard>.up.railway.app`), authenticated login.
   - Proxies `/api/` and `/health` over Railway private networking (`BACKEND_INTERNAL_URL=http://backend.railway.internal:8080`).
5. **`webhook_proxy`** (Root: `infra/webhook_proxy`, Config: `infra/webhook_proxy/railway.toml`):
   - **Public HTTPS Domain** (e.g., `https://<webhook>.up.railway.app`).
   - Proxies **only** `/api/v1/webhooks/whatsapp` (`GET`/`POST`) to `${BACKEND_INTERNAL_URL}` and returns `404` for all other paths. Replaces Cloudflare Quick Tunnel permanently.

---

## 3. Single-Worker Cutover & Database Migration Steps

### Step A — Stop Local Worker Before Final Dump
```powershell
# On laptop (prevents two workers polling/processing simultaneously)
docker compose stop worker
```

### Step B — Take Fresh Local Backup (Preserves All Baselines, Consents, Groups, Jobs, Idempotency)
```powershell
mkdir backups\railway_cutover -Force
docker exec intellekt_postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges' > backups\railway_cutover\intellekt_admissions.sql
```

### Step C — Restore into New Railway PostgreSQL
Temporarily use Railway's `DATABASE_PUBLIC_URL` during initial migration only, then disable public TCP proxy:
```powershell
psql "$env:RAILWAY_DATABASE_PUBLIC_URL" -f backups\railway_cutover\intellekt_admissions.sql
```
Verify row counts match local (`132` in `historical_student_baseline`, `7` disabled placeholders in `group_directory`, `whatsapp_consent_records`, `automation_jobs`, `webhook_idempotency`).

### Step D — Configure Service Environment Variables on Railway
- **`backend` & `worker`**:
  - `DATABASE_URL=${{Postgres.DATABASE_URL}}` (Railway private internal URL)
  - `GENIECAMPUS_RAILWAY_DATABASE_URL=<existing read-only GenieCampus PostgreSQL URL>`
  - `ENABLE_IN_PROCESS_SYNC=false`
  - `GENIECAMPUS_PAYMENT_SYNC_ENABLED=false` initially during isolated cloud check, then `true` only after local worker is stopped
  - `GENIECAMPUS_PAYMENT_TEST_ONLY=false`
  - `DOCUMIND_MODE=live`, `DOCUMIND_PRODUCTION_ACK_ENABLED=true`, `DOCUMIND_ACADEMY_MOCK_MODE=false`
  - `GOOGLE_CONTACTS_MODE=google_people_api`, `GOOGLE_CONTACTS_PRODUCTION_ENABLED=true`
  - `WHATSAPP_MODE=remote_test`, `WHATSAPP_SEND_ENABLED=false` (keep disabled until template approval & authorized testing)
  - `CORS_ALLOWED_ORIGINS=https://<dashboard>.up.railway.app`
  - Copy `JWT_SECRET_KEY`, `BACKEND_API_KEY`, `DOCUMIND_ACADEMY_API_KEY`, Google OAuth credentials, `WHATSAPP_*` tokens/secrets from `.env` (never commit to Git).
- **`dashboard`**:
  - `BACKEND_INTERNAL_URL=http://${{backend.RAILWAY_PRIVATE_DOMAIN}}:${{backend.PORT}}`
- **`webhook_proxy`**:
  - `BACKEND_INTERNAL_URL=http://${{backend.RAILWAY_PRIVATE_DOMAIN}}:${{backend.PORT}}`

---

## 4. Verification With PC Switched Off
1. Confirm local `intellekt_worker` is stopped (`docker compose stop worker` and set `GENIECAMPUS_PAYMENT_SYNC_ENABLED=false` locally).
2. Enable `GENIECAMPUS_PAYMENT_SYNC_ENABLED=true` on Railway `worker` only.
3. Verify on Railway:
   - Dashboard loads at `https://<dashboard>.up.railway.app` and Settings → **Python Automation Engine** shows `Healthy` with `last_sync_at` and `next_sync_at` advancing every 60s.
   - Meta Webhook `GET` challenge and `POST` HMAC-SHA256 pass at `https://<webhook>.up.railway.app/api/v1/webhooks/whatsapp`, while `/` and `/docs` return `404`.
   - Turn off your personal computer, wait 5 minutes, and verify `last_sync_at` continued advancing every 60s from another device.

---

## 5. Encrypted Backups, Monitoring & Rollback
- **Encrypted Off-Server Backups**: Schedule `pg_dump` + OpenSSL AES-256-CBC (`scripts/gcp_backup_encrypted.sh` adapted with Railway `DATABASE_URL` or Railway CLI) to S3/GCS/B2 daily.
- **Monitoring**: Configure Railway deployment failure/restart alerts + `GET https://<dashboard>.up.railway.app/health` uptime monitor + Settings UI `Python Automation Engine` (`healthy`, `failed_jobs`).
- **Rollback**:
  1. Set `GENIECAMPUS_PAYMENT_SYNC_ENABLED=false` on Railway `worker`.
  2. Re-enable local `worker` (`docker compose up -d worker`) or revert Git checkpoint `git checkout 7ce5faa`.
  3. Restore PostgreSQL from `backups\railway_cutover\intellekt_admissions.sql` if needed.
