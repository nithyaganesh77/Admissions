param(
    [Parameter(Mandatory = $false)]
    [string]$RailwayPublicDatabaseUrl = $env:RAILWAY_DATABASE_PUBLIC_URL
)

$ErrorActionPreference = "Stop"
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$outDir = "backups\railway_cutover"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$dumpFile = Join-Path $outDir "intellekt_admissions_$stamp.sql"

Write-Host "1. Stopping local intellekt_app worker so no concurrent polling occurs..."
docker compose stop app

Write-Host "2. Capturing local PostgreSQL row counts..."
$countSql = @"
SELECT 'historical_student_baseline' AS tbl, COUNT(*) AS cnt FROM historical_student_baseline
UNION ALL SELECT 'students', COUNT(*) FROM students
UNION ALL SELECT 'payments', COUNT(*) FROM payments
UNION ALL SELECT 'group_directory', COUNT(*) FROM group_directory
UNION ALL SELECT 'whatsapp_consent_records', COUNT(*) FROM whatsapp_consent_records
UNION ALL SELECT 'whatsapp_outbox', COUNT(*) FROM whatsapp_outbox
UNION ALL SELECT 'whatsapp_group_invite_log', COUNT(*) FROM whatsapp_group_invite_log
UNION ALL SELECT 'google_contacts_sync', COUNT(*) FROM google_contacts_sync
UNION ALL SELECT 'payment_first_fee_seen', COUNT(*) FROM payment_first_fee_seen
UNION ALL SELECT 'payment_first_sync_state', COUNT(*) FROM payment_first_sync_state
UNION ALL SELECT 'automation_worker_state', COUNT(*) FROM automation_worker_state
UNION ALL SELECT 'automation_jobs', COUNT(*) FROM automation_jobs
UNION ALL SELECT 'webhook_idempotency', COUNT(*) FROM webhook_idempotency
ORDER BY tbl;
"@
$countSql | docker exec -i intellekt_postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'

Write-Host "3. Creating clean portable pg_dump at $dumpFile ..."
docker exec intellekt_postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges --clean --if-exists' > $dumpFile
if ((Get-Item $dumpFile).Length -lt 10000) {
    throw "Dump file $dumpFile looks unexpectedly small; aborting."
}
Write-Host "Dump created: $dumpFile ($((Get-Item $dumpFile).Length) bytes)"

if (-not $RailwayPublicDatabaseUrl) {
    Write-Host ""
    Write-Host "RAILWAY_DATABASE_PUBLIC_URL not provided. Dump is ready at: $dumpFile"
    Write-Host "To restore into Railway Postgres, run:"
    Write-Host "  `$env:RAILWAY_DATABASE_PUBLIC_URL = '<paste Postgres.DATABASE_PUBLIC_URL>'"
    Write-Host "  .\scripts\railway_migrate_db.ps1"
    exit 0
}

Write-Host "4. Restoring dump into Railway Postgres (using postgres:16-alpine client)..."
Get-Content -Raw $dumpFile | docker run --rm -i postgres:16-alpine psql "$RailwayPublicDatabaseUrl" -v ON_ERROR_STOP=1

Write-Host "5. Verifying row counts in Railway Postgres..."
$countSql | docker run --rm -i postgres:16-alpine psql "$RailwayPublicDatabaseUrl"

Write-Host ""
Write-Host "Migration complete. Disable Public Networking on the Railway Postgres service after verifying."
