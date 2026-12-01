#!/usr/bin/env bash
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-./backups}"
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
mkdir -p "$BACKUP_DIR"

echo "Creating compressed PostgreSQL backup..."
docker exec intellekt_postgres pg_dump -U "${POSTGRES_USER:-intellekt_app}" "${POSTGRES_DB:-intellekt_admissions}" | gzip > "${BACKUP_DIR}/intellekt_admissions_${TIMESTAMP}.sql.gz"
echo "Backup saved to ${BACKUP_DIR}/intellekt_admissions_${TIMESTAMP}.sql.gz"

# To restore:
# gunzip -c backups/intellekt_admissions_<TIMESTAMP>.sql.gz | docker exec -i intellekt_postgres psql -U intellekt_app -d intellekt_admissions
