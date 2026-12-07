"""Tests for the dedicated Python Automation Engine worker and queue recovery."""
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from api.db import get_db_conn  # noqa: E402
from api.main import app  # noqa: E402
from api.security import create_access_token  # noqa: E402
from worker.main import (  # noqa: E402
    claim_next_job,
    complete_job,
    enqueue_automation_job,
    fail_or_backoff_job,
    mark_job_needs_reconciliation,
    recover_stale_locks,
)

client = TestClient(app)


def _admin_hdr() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token('admin', 'admin')}"}


def test_worker_queue_locking_backoff_reconciliation_and_retry():
    idem = f"test-worker-job:{uuid.uuid4().hex[:8]}"
    job_id = enqueue_automation_job(
        job_type="post_receipt_onboarding",
        idempotency_key=idem,
        ia_number="IA-SYNTHETIC-TEST",
        payload={"is_first_payment": True},
        max_attempts=3,
    )
    try:
        # 1. Claim with SKIP LOCKED; second worker cannot double-claim
        claimed = claim_next_job("worker-test-a")
        assert claimed is not None and claimed["id"] == job_id
        assert claim_next_job("worker-test-b") is None

        # 2. Simulate stale lock recovery (container crash/restart)
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE automation_jobs SET locked_at = NOW() - INTERVAL '10 minutes' WHERE id = %s",
                    (job_id,),
                )
        recovered = recover_stale_locks(stale_seconds=300)
        assert recovered >= 1

        # 3. Claim again and test exponential backoff
        claimed2 = claim_next_job("worker-test-b")
        assert claimed2 is not None and claimed2["id"] == job_id
        outcome = fail_or_backoff_job(claimed2, "Temporary connection reset")
        assert outcome == "retry_scheduled"

        # 4. Flag ambiguous external API outcome for reconciliation
        mark_job_needs_reconciliation(job_id, "IA-SYNTHETIC-TEST", "post_receipt_onboarding", "DocuMind timeout after submit")
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT status, ambiguous_reason FROM automation_jobs WHERE id = %s", (job_id,))
                row = cur.fetchone()
                assert row["status"] == "needs_reconciliation"
                assert "timeout" in row["ambiguous_reason"].lower()

        # 5. Admin retry endpoint resets job to pending
        r_retry = client.post(f"/api/v1/automation/jobs/{job_id}/retry", headers=_admin_hdr())
        assert r_retry.status_code == 200
        assert r_retry.json()["job"]["status"] == "pending"

        # 6. Complete job cleanly
        claimed3 = claim_next_job("worker-test-c")
        assert claimed3 is not None and claimed3["id"] == job_id
        complete_job(job_id)
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM automation_jobs WHERE id = %s", (job_id,))
                cur.execute("DELETE FROM automation_logs WHERE ia_number = 'IA-SYNTHETIC-TEST'")


def test_integrations_status_uses_python_automation_not_n8n():
    r = client.get("/api/v1/integrations/status", headers=_admin_hdr())
    assert r.status_code == 200
    keys = [i["key"] for i in r.json()["integrations"]]
    assert "python_automation" in keys
    assert "n8n" not in keys
    assert "automation_engine" in r.json()
