#!/usr/bin/env bash
set -euo pipefail

echo "Removing any legacy workflows from n8n..."
docker exec -i intellekt_postgres psql -U "${POSTGRES_USER:-intellekt_app}" -d "${POSTGRES_DB:-intellekt_admissions}" -c "DELETE FROM workflow_entity;"

echo "Importing the 2 consolidated workflows..."
docker exec intellekt_n8n n8n import:workflow --input=/home/node/workflows/01_enquiry_and_followup.json
docker exec intellekt_n8n n8n import:workflow --input=/home/node/workflows/02_admission_payment_onboarding.json

echo "Publishing/activating workflows..."
for wf_id in $(docker exec intellekt_n8n n8n list:workflow | cut -d'|' -f1); do
  docker exec intellekt_n8n n8n publish:workflow --id="$wf_id" || docker exec intellekt_n8n n8n update:workflow --id="$wf_id" --active=true
done

echo "Restarting n8n to register webhooks..."
docker compose restart n8n
