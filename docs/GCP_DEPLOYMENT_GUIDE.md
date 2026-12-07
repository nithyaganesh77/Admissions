# Intellekt Academy — Google Cloud (Debian 13) Deployment & Operations

## 1. Architecture
- `intellekt_postgres` (`127.0.0.1:5432`): PostgreSQL 16 with `automation_worker_state`, `automation_jobs` (transactional outbox & `FOR UPDATE SKIP LOCKED`), `historical_student_baseline`, and `group_directory`.
- `intellekt_backend` (`127.0.0.1:8000`): FastAPI HTTP server (`ENABLE_IN_PROCESS_SYNC=false` so it never competes with the worker).
- `intellekt_worker`: Dedicated Python Automation Engine (`python -m worker.main`) polling Railway read-only every 60s under PostgreSQL advisory lock `918273645`.
- `intellekt_dashboard` (`127.0.0.1:8501`): React + Nginx dashboard (access via SSH port-forward or IAP only).
- `intellekt_webhook_proxy` (`127.0.0.1:8090`): Nginx proxy exposing **only** `/api/v1/webhooks/whatsapp`.
- `intellekt_cloudflared`: Named Cloudflare Tunnel routing `https://<your-webhook-domain>/api/v1/webhooks/whatsapp` to `http://webhook_proxy:8090`.

## 2. Single-Worker Cutover Rule (Laptop vs Google Cloud)
**Never run production workers on both the laptop and GCE simultaneously.**
1. Keep `GENIECAMPUS_PAYMENT_SYNC_ENABLED=false` on GCE during isolated testing.
2. When promoting GCE to production, stop the laptop worker (`docker compose stop worker`) and set `GENIECAMPUS_PAYMENT_SYNC_ENABLED=false` on the laptop `.env` before setting `GENIECAMPUS_PAYMENT_SYNC_ENABLED=true` on GCE.

## 3. Deploy on Debian 13 GCE
```bash
chmod 600 .env
chmod 700 credentials
docker compose -f docker-compose.gcp.yml up -d --build
```

## 4. Encrypted Backups & Restore
```bash
# Backup (cron daily at 02:00 IST)
BACKUP_ENCRYPTION_PASSPHRASE="<strong-passphrase>" GCS_BACKUP_BUCKET="gs://<bucket>/intellekt" ./scripts/gcp_backup_encrypted.sh

# Restore
openssl enc -d -aes-256-cbc -pbkdf2 -in intellekt_backup_YYYYMMDD_HHMMSS.tar.gz.enc -pass env:BACKUP_ENCRYPTION_PASSPHRASE | tar -xzf - -C /tmp/restore
docker exec -i intellekt_postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < /tmp/restore/intellekt_admissions.sql
```

## 5. Monitoring (cron every 5 minutes)
```bash
*/5 * * * * cd /opt/intellekt-admissions && ./scripts/gcp_monitor.sh >> /var/log/intellekt_monitor.log 2>&1
```
