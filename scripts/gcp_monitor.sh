#!/usr/bin/env bash
set -euo pipefail

# Health & resource monitor for Debian 13 GCE deployment (worker heartbeat, failed jobs, disk, memory).
MAX_DISK_PCT="${MAX_DISK_PCT:-85}"
MAX_MEM_PCT="${MAX_MEM_PCT:-85}"

DISK_PCT="$(df -P / | awk 'NR==2 {gsub(/%/, "", $5); print $5}')"
MEM_PCT="$(free | awk '/Mem:/ {printf("%d", ($3/$2)*100)}')"

echo "[$(date -Is)] Disk=${DISK_PCT}% Memory=${MEM_PCT}%"

if (( DISK_PCT > MAX_DISK_PCT )); then
  echo "ALERT: Disk usage ${DISK_PCT}% exceeds ${MAX_DISK_PCT}%" >&2
  exit 2
fi

if (( MEM_PCT > MAX_MEM_PCT )); then
  echo "ALERT: Memory usage ${MEM_PCT}% exceeds ${MAX_MEM_PCT}%" >&2
  exit 3
fi

docker exec intellekt_backend python -c "
from datetime import datetime, timezone
from api.db import get_db_conn
with get_db_conn() as conn:
    with conn.cursor() as cur:
        cur.execute('SELECT worker_id, status, heartbeat_at, last_sync_status FROM automation_worker_state WHERE id=1')
        w = cur.fetchone()
        cur.execute(\"SELECT COUNT(*) AS c FROM automation_jobs WHERE status IN ('failed', 'needs_reconciliation')\")
        bad = cur.fetchone()['c']
assert w and w['heartbeat_at'], 'Worker heartbeat missing'
age = (datetime.now(timezone.utc) - w['heartbeat_at']).total_seconds()
print(f\"Worker={w['worker_id']} status={w['status']} heartbeat_age={int(age)}s failed_or_reconcile={bad}\")
assert age < 180, f'Worker heartbeat stale ({age}s)'
"
