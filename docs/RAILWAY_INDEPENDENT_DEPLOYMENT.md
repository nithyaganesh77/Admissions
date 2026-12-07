# Intellekt Academy — Minimum-Cost Railway Cloud Deployment Plan

## 1. Optimized 2-Service Architecture
Instead of running 4 separate application containers, Intellekt Academy runs as **1 application service + 1 managed PostgreSQL service** in a new, separate Railway project:

1. **`intellekt-app`** (Root `Dockerfile` + `railway.toml`):
   - Serves the compiled **React dashboard** (`/` and `/assets/*`).
   - Runs the **FastAPI backend** (`/api/v1/*`, JWT + RBAC authentication preserved).
   - Serves the **WhatsApp Cloud API webhook** (`/api/v1/webhooks/whatsapp`, challenge + `X-Hub-Signature-256` HMAC-SHA256 verification).
   - Runs the **embedded Python Automation Engine** (`worker_loop`, `--workers 1`, PostgreSQL advisory lock `918273645`, `FOR UPDATE SKIP LOCKED`, 60s read-only Railway `fees` polling).
2. **`Postgres`** (Railway Managed PostgreSQL):
   - Private internal networking only (`DATABASE_URL`), no public TCP access after migration.

## 2. Benchmarked Memory & Monthly Cost Estimate
Measured steady-state container usage (`docker stats --no-stream`):
- `intellekt_app`: **59.62 MiB** RAM (peaking ~125 MiB during startup), `0.12%` CPU
- `intellekt_postgres`: **31.38 MiB** RAM, `0.00%` CPU
- **Combined Steady-State RAM**: **~91 MiB (~0.09–0.15 GB)**

At Railway metered rates (`$20/vCPU/mo`, `$10/GB RAM/mo`, `$0.15/GB storage/mo`, internal networking free):
- Memory (~0.18–0.25 GB avg): **~$1.80 – $2.50 / mo**
- Compute (~0.02–0.05 avg vCPU): **~$0.40 – $1.00 / mo**
- PostgreSQL Volume (1–5 GB): **~$0.15 – $0.75 / mo**
- External Egress (< 5 GB): **~$0.05 – $0.25 / mo**
- **Estimated Raw Usage**: **~$2.40 – $4.50 / mo** (fits inside the **Railway Hobby Plan $5/mo** minimum credit!).

> Do not provision paid services until approved.

## 3. Single-Worker Cutover & Migration Steps
1. Stop local app/worker before final dump so two workers never run concurrently:
   ```powershell
   docker compose stop app
   mkdir backups\railway_cutover -Force
   docker exec intellekt_postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges' > backups\railway_cutover\intellekt_admissions.sql
   ```
2. Restore into the new Railway PostgreSQL service (via temporary public TCP URL, then disable public TCP access):
   ```powershell
   psql "$env:RAILWAY_DATABASE_PUBLIC_URL" -f backups\railway_cutover\intellekt_admissions.sql
   ```
3. Deploy `intellekt-app` from `nithyaganesh77/Admissions` (`main`, `railway.toml`) with:
   - `DATABASE_URL=${{Postgres.DATABASE_URL}}`
   - `GENIECAMPUS_RAILWAY_DATABASE_URL=<existing read-only GenieCampus PostgreSQL URL>`
   - `ENABLE_EMBEDDED_WORKER=true`, `ENABLE_IN_PROCESS_SYNC=false`
   - `GENIECAMPUS_PAYMENT_SYNC_ENABLED=false` during initial smoke check, then `true` only with local `intellekt_app` stopped
   - `WHATSAPP_SEND_ENABLED=false`
   - `CORS_ALLOWED_ORIGINS=https://<app>.up.railway.app`
4. Public URLs on Railway:
   - Authenticated Dashboard: `https://<app>.up.railway.app`
   - WhatsApp Webhook Callback URL: `https://<app>.up.railway.app/api/v1/webhooks/whatsapp`

## 4. Rollback
Set `GENIECAMPUS_PAYMENT_SYNC_ENABLED=false` on Railway `intellekt-app`, re-start local `docker compose up -d`, or `git checkout 4935eb3` and restore `backups\railway_cutover\intellekt_admissions.sql`.
