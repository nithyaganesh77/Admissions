"""
Dedicated Python Automation Engine Worker (independent of FastAPI).

Replaces n8n with a PostgreSQL-backed persistent job queue, advisory lock for
60-second Railway fee polling, transactional outbox, exponential backoff,
stale-lock recovery, and ambiguous external API outcome reconciliation.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import socket
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from api.config import get_settings
from api.db import get_db_conn
from services.billing_queue_service import retry_due_billing_items
from services.payment_first_sync_service import (
    is_historical_student,
    process_pending_group_invitations,
    reconcile_and_retry_whatsapp_outbox,
    resume_post_receipt_onboarding,
    retry_failed_google_contacts,
    sync_confirmed_payments,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("intellekt.worker")

RAILWAY_POLL_ADVISORY_LOCK_ID = 918273645
STALE_LOCK_SECONDS = 300


class AmbiguousExternalOutcomeError(RuntimeError):
    """Raised when an external API call timed out or returned an uncertain state."""


def make_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


def assert_worker_healthy(max_age_seconds: int = 180) -> None:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT status, heartbeat_at FROM automation_worker_state WHERE id = 1")
            row = cur.fetchone()
    if not row or not row.get("heartbeat_at"):
        raise RuntimeError("Worker heartbeat missing")
    age = (datetime.now(timezone.utc) - row["heartbeat_at"]).total_seconds()
    if age >= max_age_seconds or row.get("status") == "stopped":
        raise RuntimeError(f"Worker unhealthy: status={row.get('status')} age={age:.1f}s")


def update_worker_state(
    *,
    worker_id: str,
    status: str,
    last_sync_at: datetime | None = None,
    next_sync_at: datetime | None = None,
    last_sync_status: str | None = None,
    last_sync_error: str | None = None,
    started_at: datetime | None = None,
) -> None:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO automation_worker_state (
                    id, worker_id, status, heartbeat_at, last_sync_at, next_sync_at,
                    last_sync_status, last_sync_error, started_at, updated_at
                )
                VALUES (1, %s, %s, NOW(), %s, %s, %s, %s, COALESCE(%s, NOW()), NOW())
                ON CONFLICT (id) DO UPDATE SET
                    worker_id = EXCLUDED.worker_id,
                    status = EXCLUDED.status,
                    heartbeat_at = NOW(),
                    last_sync_at = COALESCE(EXCLUDED.last_sync_at, automation_worker_state.last_sync_at),
                    next_sync_at = COALESCE(EXCLUDED.next_sync_at, automation_worker_state.next_sync_at),
                    last_sync_status = COALESCE(EXCLUDED.last_sync_status, automation_worker_state.last_sync_status),
                    last_sync_error = CASE
                        WHEN EXCLUDED.last_sync_status = 'ok' THEN NULL
                        ELSE COALESCE(EXCLUDED.last_sync_error, automation_worker_state.last_sync_error)
                    END,
                    started_at = COALESCE(automation_worker_state.started_at, EXCLUDED.started_at, NOW()),
                    updated_at = NOW()
                """,
                (
                    worker_id,
                    status,
                    last_sync_at,
                    next_sync_at,
                    last_sync_status,
                    last_sync_error[:500] if last_sync_error else None,
                    started_at,
                ),
            )


def enqueue_automation_job(
    *,
    job_type: str,
    idempotency_key: str,
    ia_number: str | None = None,
    payload: dict[str, Any] | None = None,
    max_attempts: int = 5,
    run_after: datetime | None = None,
) -> int:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO automation_jobs (
                    job_type, idempotency_key, ia_number, payload, status, max_attempts, run_after
                )
                VALUES (%s, %s, %s, %s::jsonb, 'pending', %s, COALESCE(%s, NOW()))
                ON CONFLICT (idempotency_key) DO UPDATE SET
                    updated_at = NOW()
                RETURNING id
                """,
                (
                    job_type,
                    idempotency_key,
                    ia_number,
                    json.dumps(payload or {}),
                    max_attempts,
                    run_after,
                ),
            )
            return int(cur.fetchone()["id"])


def recover_stale_locks(stale_seconds: int = STALE_LOCK_SECONDS) -> int:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE automation_jobs
                SET status = 'retry_scheduled',
                    locked_by = NULL,
                    locked_at = NULL,
                    run_after = NOW(),
                    last_error = COALESCE(last_error, 'Recovered stale lock after worker restart'),
                    updated_at = NOW()
                WHERE status = 'processing'
                  AND locked_at < NOW() - (%s || ' seconds')::interval
                RETURNING id
                """,
                (str(int(stale_seconds)),),
            )
            rows = cur.fetchall()
            if rows:
                logger.warning("Recovered %s stale automation_jobs locks", len(rows))
            return len(rows)


def claim_next_job(worker_id: str) -> dict[str, Any] | None:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                WITH candidate AS (
                    SELECT id
                    FROM automation_jobs
                    WHERE status IN ('pending', 'retry_scheduled')
                      AND run_after <= NOW()
                    ORDER BY run_after ASC, id ASC
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                UPDATE automation_jobs j
                SET status = 'processing',
                    locked_by = %s,
                    locked_at = NOW(),
                    attempts = j.attempts + 1,
                    updated_at = NOW()
                FROM candidate
                WHERE j.id = candidate.id
                RETURNING j.*
                """,
                (worker_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None


def complete_job(job_id: int) -> None:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE automation_jobs
                SET status = 'completed',
                    locked_by = NULL,
                    locked_at = NULL,
                    completed_at = NOW(),
                    last_error = NULL,
                    ambiguous_reason = NULL,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (job_id,),
            )


def mark_job_needs_reconciliation(job_id: int, ia_number: str | None, job_type: str, reason: str) -> None:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE automation_jobs
                SET status = 'needs_reconciliation',
                    locked_by = NULL,
                    locked_at = NULL,
                    ambiguous_reason = %s,
                    last_error = %s,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (reason[:500], reason[:500], job_id),
            )
            cur.execute(
                """
                INSERT INTO automation_logs (workflow_name, ia_number, status, error_message)
                VALUES (%s, %s, 'warning', %s)
                """,
                (f"worker:{job_type}", ia_number, f"Flagged for reconciliation: {reason[:300]}"),
            )


def fail_or_backoff_job(job: dict[str, Any], error_msg: str) -> str:
    attempts = int(job.get("attempts") or 1)
    max_attempts = int(job.get("max_attempts") or 5)
    job_id = int(job["id"])

    if attempts >= max_attempts:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE automation_jobs
                    SET status = 'failed',
                        locked_by = NULL,
                        locked_at = NULL,
                        last_error = %s,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (error_msg[:500], job_id),
                )
                cur.execute(
                    """
                    INSERT INTO automation_logs (workflow_name, ia_number, status, error_message, retry_count)
                    VALUES (%s, %s, 'error', %s, %s)
                    """,
                    (f"worker:{job['job_type']}", job.get("ia_number"), error_msg[:300], attempts),
                )
        return "failed"

    delay_seconds = min(1800, 30 * (2 ** max(0, attempts - 1)))
    next_run = datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE automation_jobs
                SET status = 'retry_scheduled',
                    locked_by = NULL,
                    locked_at = NULL,
                    run_after = %s,
                    last_error = %s,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (next_run, error_msg[:500], job_id),
            )
    return "retry_scheduled"


async def execute_job(job: dict[str, Any], timeout_seconds: float = 90.0) -> None:
    job_type = str(job["job_type"])
    ia_number = job.get("ia_number")
    payload = job.get("payload") or {}

    if ia_number and is_historical_student(ia_number) and job_type != "railway_fee_poll":
        logger.info("Skipping historical student job %s (%s)", job["id"], ia_number)
        return
    if ia_number and job_type != "railway_fee_poll":
        from services.payment_first_sync_service import is_student_archived

        if is_student_archived(ia_number):
            logger.info("Skipping archived student job %s (%s)", job["id"], ia_number)
            return

    async def _run() -> None:
        if job_type == "railway_fee_poll":
            res = await sync_confirmed_payments()
            if res.get("status") == "failed":
                raise RuntimeError(res.get("error") or "Railway poll failed")
            return

        if job_type == "post_receipt_onboarding":
            if not ia_number and not payload.get("transaction_ref"):
                raise ValueError("ia_number or transaction_ref required for post_receipt_onboarding")
            res = await resume_post_receipt_onboarding(
                transaction_ref=payload.get("transaction_ref"),
                ia_number=ia_number,
                is_first_payment=payload.get("is_first_payment"),
            )
            if res.get("status") in ("blocked_historical", "blocked_historical_student"):
                return
            if str(res.get("contact_sync_status") or "").startswith("Failed"):
                raise RuntimeError(str(res.get("contact_sync_status")))
            return

        raise ValueError(f"Unknown job_type: {job_type}")

    try:
        await asyncio.wait_for(_run(), timeout=timeout_seconds)
    except (asyncio.TimeoutError, httpx.TimeoutException) as exc:
        raise AmbiguousExternalOutcomeError(f"External request timed out; outcome uncertain ({exc})") from exc


async def process_pending_jobs(worker_id: str, max_jobs: int = 20) -> int:
    processed = 0
    for _ in range(max_jobs):
        job = claim_next_job(worker_id)
        if not job:
            break
        processed += 1
        try:
            await execute_job(job)
            complete_job(int(job["id"]))
        except AmbiguousExternalOutcomeError as exc:
            logger.warning("Job %s flagged for reconciliation: %s", job["id"], exc)
            mark_job_needs_reconciliation(int(job["id"]), job.get("ia_number"), job["job_type"], str(exc))
        except Exception as exc:
            outcome = fail_or_backoff_job(job, str(exc))
            logger.warning("Job %s %s: %s", job["id"], outcome, exc)
    return processed


async def run_recovery_sweep() -> dict[str, Any]:
    """
    Execute bounded, idempotent background recovery sweeps for:
    1. Due/Stage-held DocuMind billing_queue items (and post-receipt onboarding resume)
    2. Failed/Stage-3-held Google Contacts (and held one-time group invites)
    3. Uncertain WhatsApp reconciliation + failed/Stage-4-held WhatsApp outbox retries
    """
    settings = get_settings()
    summary: dict[str, Any] = {}
    if settings.documind_production_ack_enabled or settings.documind_mode == "mock":
        try:
            summary["billing_queue"] = await retry_due_billing_items()
        except Exception as exc:
            logger.warning("Recovery sweep billing_queue error: %s", exc)
            summary["billing_queue"] = {"error": str(exc)[:200]}

    if settings.google_contacts_production_enabled or settings.geniecampus_payment_test_only:
        try:
            allowed = {x.strip() for x in (settings.geniecampus_payment_allowed_roll_nos or "").split(",") if x.strip()}
            summary["google_contacts"] = await retry_failed_google_contacts(
                test_only=bool(settings.geniecampus_payment_test_only),
                allowed_rolls=allowed if settings.geniecampus_payment_test_only else None,
            )
        except Exception as exc:
            logger.warning("Recovery sweep google_contacts error: %s", exc)
            summary["google_contacts"] = {"error": str(exc)[:200]}

    try:
        summary["whatsapp_outbox"] = await reconcile_and_retry_whatsapp_outbox()
    except Exception as exc:
        logger.warning("Recovery sweep whatsapp_outbox error: %s", exc)
        summary["whatsapp_outbox"] = {"error": str(exc)[:200]}

    try:
        summary["pending_group_invitations"] = await process_pending_group_invitations()
    except Exception as exc:
        logger.warning("Recovery sweep pending_group_invitations error: %s", exc)
        summary["pending_group_invitations"] = {"error": str(exc)[:200]}
    return summary


async def run_poll_cycle(worker_id: str, interval_seconds: int) -> dict[str, Any]:
    """Run one locked Railway payment-first poll cycle + durable recovery sweep and update worker state."""
    now = datetime.now(timezone.utc)
    next_at = now + timedelta(seconds=interval_seconds)
    update_worker_state(worker_id=worker_id, status="running", next_sync_at=next_at)

    lock_acquired = False
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s) AS locked", (RAILWAY_POLL_ADVISORY_LOCK_ID,))
            lock_acquired = bool(cur.fetchone()["locked"])
            if lock_acquired:
                try:
                    res = await sync_confirmed_payments()
                    res["recovery_sweep"] = await run_recovery_sweep()
                finally:
                    cur.execute("SELECT pg_advisory_unlock(%s)", (RAILWAY_POLL_ADVISORY_LOCK_ID,))
            else:
                return {"status": "skipped_locked"}

    status_val = "ok" if res.get("status") != "failed" else "error"
    update_worker_state(
        worker_id=worker_id,
        status="idle",
        last_sync_at=datetime.now(timezone.utc),
        next_sync_at=datetime.now(timezone.utc) + timedelta(seconds=interval_seconds),
        last_sync_status=status_val,
        last_sync_error=res.get("error"),
    )
    return res


async def worker_loop(install_signal_handlers: bool = True) -> None:
    settings = get_settings()
    interval = max(15, int(settings.geniecampus_payment_sync_interval_seconds or 60))
    worker_id = make_worker_id()
    started_at = datetime.now(timezone.utc)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    if install_signal_handlers:
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass

    logger.info("Python Automation Worker %s starting (interval=%ss)", worker_id, interval)
    update_worker_state(worker_id=worker_id, status="idle", started_at=started_at)
    recover_stale_locks()

    next_poll_monotonic = 0.0
    while not stop_event.is_set():
        try:
            recover_stale_locks()
            await process_pending_jobs(worker_id)

            now_mono = loop.time()
            if settings.geniecampus_payment_sync_enabled and now_mono >= next_poll_monotonic:
                try:
                    await run_poll_cycle(worker_id, interval)
                finally:
                    next_poll_monotonic = loop.time() + interval
            else:
                update_worker_state(worker_id=worker_id, status="idle")
        except Exception as exc:
            logger.exception("Worker loop iteration error: %s", exc)
            update_worker_state(worker_id=worker_id, status="error", last_sync_status="error", last_sync_error=str(exc))

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            pass

    update_worker_state(worker_id=worker_id, status="stopped")
    logger.info("Python Automation Worker %s stopped cleanly", worker_id)


def main() -> None:
    asyncio.run(worker_loop())


if __name__ == "__main__":
    main()
