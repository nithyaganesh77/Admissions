#!/usr/bin/env bash
set -euo pipefail

# Encrypted off-server backup for Intellekt Academy (PostgreSQL + .env + credentials).
# Usage:
#   BACKUP_ENCRYPTION_PASSPHRASE="..." GCS_BACKUP_BUCKET="gs://your-bucket/backups" ./scripts/gcp_backup_encrypted.sh

BACKUP_DIR="${BACKUP_DIR:-/var/backups/intellekt}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
STAMP="$(date +%Y%m%d_%H%M%S)"
WORK_DIR="$(mktemp -d)"
ARCHIVE="${BACKUP_DIR}/intellekt_backup_${STAMP}.tar.gz.enc"

if [[ -z "${BACKUP_ENCRYPTION_PASSPHRASE:-}" ]]; then
  echo "ERROR: BACKUP_ENCRYPTION_PASSPHRASE must be set" >&2
  exit 1
fi

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"
trap 'rm -rf "${WORK_DIR}"' EXIT

docker exec intellekt_postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "${WORK_DIR}/intellekt_admissions.sql"
cp .env "${WORK_DIR}/.env"
if [[ -d credentials ]]; then
  cp -r credentials "${WORK_DIR}/credentials"
fi

tar -czf - -C "${WORK_DIR}" . | \
  openssl enc -aes-256-cbc -salt -pbkdf2 -pass env:BACKUP_ENCRYPTION_PASSPHRASE -out "${ARCHIVE}"

chmod 600 "${ARCHIVE}"
echo "Encrypted backup created: ${ARCHIVE}"

if [[ -n "${GCS_BACKUP_BUCKET:-}" ]] && command -v gcloud >/dev/null 2>&1; then
  gcloud storage cp "${ARCHIVE}" "${GCS_BACKUP_BUCKET}/"
  echo "Uploaded off-server backup to ${GCS_BACKUP_BUCKET}/"
fi

find "${BACKUP_DIR}" -type f -name "intellekt_backup_*.tar.gz.enc" -mtime "+${RETENTION_DAYS}" -delete
