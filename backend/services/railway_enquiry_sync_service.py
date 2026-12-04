"""
Read-only enquiry synchronization from Railway PostgreSQL (intellekt_automation_readonly).
- Queries only the 10 approved non-sensitive columns on public.enquiries.
- Records existing enquiries as the initial baseline without creating contacts.
- Polls every 60 seconds (only when GENIECAMPUS_READONLY_SYNC_ENABLED=true).
- Persists high-watermark (last_synced_id) and seen remote IDs in PostgreSQL.
- Saves new enquiries locally and syncs contacts via GoogleContactsClient.
- Never modifies Railway records or accesses unapproved columns/tables.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable
import psycopg

from api.config import get_settings
from api.db import get_db_conn
from api.security import normalize_indian_phone
from integrations.google_contacts import GoogleContactsClient, format_google_contact_name
from services.enquiry_service import process_enquiry

logger = logging.getLogger(__name__)

APPROVED_ENQUIRY_COLUMNS = (
    "id, enq_id, student_name, parent_name, mobile_number, "
    "secondary_contact, class_board, subjects, status, created_at, "
    "academic_year_from, academic_year_to, batch"
)


def _open_railway_readonly_conn() -> psycopg.Connection:
    settings = get_settings()
    if not (
        settings.geniecampus_readonly_db_host
        and settings.geniecampus_readonly_db_user
        and settings.geniecampus_readonly_db_password
    ):
        raise RuntimeError("Railway read-only database credentials are not configured.")
    return psycopg.connect(
        host=settings.geniecampus_readonly_db_host,
        port=settings.geniecampus_readonly_db_port,
        dbname=settings.geniecampus_readonly_db_name,
        user=settings.geniecampus_readonly_db_user,
        password=settings.geniecampus_readonly_db_password,
        sslmode=settings.geniecampus_readonly_db_sslmode,
        connect_timeout=15,
    )


def _parse_class_board(raw: str | None) -> tuple[str, str]:
    text = (raw or "").strip()
    if "-" in text:
        left, right = [p.strip() for p in text.split("-", 1)]
        if any(ch.isdigit() for ch in left) and not any(ch.isdigit() for ch in right):
            return left or "Unknown", right or "CBSE"
        return right or "Unknown", left or "CBSE"
    return text or "Unknown", "CBSE"


def _parse_subjects(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [s.strip() for s in str(raw).split(",") if s.strip()]


def _safe_optional_phone(raw: str | None) -> str | None:
    if not raw or not str(raw).strip():
        return None
    try:
        return normalize_indian_phone(raw)
    except ValueError:
        return None


def get_sync_state() -> dict[str, Any]:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT baseline_initialized, baseline_max_id, baseline_count,
                       baseline_initialized_at, last_synced_id, synced_count,
                       last_run_at, last_status, last_error
                FROM railway_enquiry_sync_state
                WHERE id = 1
                """
            )
            row = cur.fetchone()
    if not row:
        return {
            "baseline_initialized": False,
            "baseline_max_id": 0,
            "baseline_count": 0,
            "last_synced_id": 0,
            "synced_count": 0,
            "last_status": "Uninitialized",
        }
    return dict(row)


def initialize_baseline(conn_factory: Callable[[], Any] | None = None) -> dict[str, Any]:
    """
    Record existing Railway enquiries as the initial baseline without creating local enquiries or contacts.
    """
    state = get_sync_state()
    if state.get("baseline_initialized"):
        return {"status": "already_initialized", **state}

    factory = conn_factory or _open_railway_readonly_conn
    try:
        with factory() as rconn:
            with rconn.cursor() as rcur:
                rcur.execute("SELECT COALESCE(MAX(id), 0), COUNT(*) FROM public.enquiries;")
                max_id, total_count = rcur.fetchone()

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE railway_enquiry_sync_state
                    SET baseline_initialized = TRUE,
                        baseline_max_id = %s,
                        baseline_count = %s,
                        baseline_initialized_at = NOW(),
                        last_synced_id = %s,
                        last_run_at = NOW(),
                        last_status = 'Baseline Recorded',
                        last_error = NULL
                    WHERE id = 1
                    """,
                    (int(max_id or 0), int(total_count or 0), int(max_id or 0)),
                )
        return {
            "status": "baseline_recorded",
            "baseline_max_id": int(max_id or 0),
            "baseline_count": int(total_count or 0),
            "last_synced_id": int(max_id or 0),
        }
    except Exception as exc:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE railway_enquiry_sync_state
                    SET last_run_at = NOW(), last_status = 'Failed', last_error = %s
                    WHERE id = 1
                    """,
                    (str(exc)[:500],),
                )
        return {"status": "failed", "error": str(exc)}


async def sync_new_enquiries(
    conn_factory: Callable[[], Any] | None = None,
    contacts_client: GoogleContactsClient | None = None,
) -> dict[str, Any]:
    """
    Poll Railway public.enquiries for id > last_synced_id, save new enquiries locally,
    and trigger Google Contacts sync without duplicating enquiries or contacts.
    """
    state = get_sync_state()
    if not state.get("baseline_initialized"):
        base_res = initialize_baseline(conn_factory=conn_factory)
        if base_res.get("status") == "failed":
            return base_res
        return {"status": "baseline_recorded", "new_enquiries": 0, **base_res}

    baseline_max_id = int(state.get("baseline_max_id") or 0)
    last_synced_id = int(state.get("last_synced_id") or 0)
    # Look back 20 IDs (never below baseline_max_id) so late-committed MVCC transactions
    # with lower sequence IDs are still picked up while railway_enquiry_sync_seen prevents duplicates.
    query_after_id = max(baseline_max_id, last_synced_id - 20)
    factory = conn_factory or _open_railway_readonly_conn
    gc = contacts_client or GoogleContactsClient()

    try:
        with factory() as rconn:
            with rconn.cursor() as rcur:
                rcur.execute(
                    f"""
                    SELECT {APPROVED_ENQUIRY_COLUMNS}
                    FROM public.enquiries
                    WHERE id > %s
                    ORDER BY id ASC
                    """,
                    (query_after_id,),
                )
                rows = rcur.fetchall()
    except Exception as exc:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE railway_enquiry_sync_state
                    SET last_run_at = NOW(), last_status = 'Failed', last_error = %s
                    WHERE id = 1
                    """,
                    (str(exc)[:500],),
                )
        logger.warning("Railway read-only enquiry poll failed: %s", exc)
        return {"status": "failed", "error": str(exc), "new_enquiries": 0}

    processed = 0
    skipped = 0
    for row in rows:
        (
            remote_id,
            enq_id,
            student_name,
            parent_name,
            mobile_number,
            secondary_contact,
            class_board_raw,
            subjects_raw,
            enq_status,
            _created_at,
            academic_year_from,
            academic_year_to,
            batch,
        ) = row

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM railway_enquiry_sync_seen WHERE remote_id = %s",
                    (int(remote_id),),
                )
                already_seen = cur.fetchone() is not None
        if already_seen:
            skipped += 1
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE railway_enquiry_sync_state SET last_synced_id = GREATEST(last_synced_id, %s) WHERE id = 1",
                        (int(remote_id),),
                    )
            continue

        raw_phone = mobile_number or secondary_contact
        opt_student_phone = _safe_optional_phone(secondary_contact)
        if opt_student_phone == _safe_optional_phone(raw_phone):
            opt_student_phone = None
        class_grade, board = _parse_class_board(class_board_raw)
        local_res = process_enquiry(
            {
                "student_name": student_name or "Intellekt Enquiry",
                "parent_name": parent_name or "Parent",
                "parent_phone": raw_phone,
                "student_phone": opt_student_phone,
                "class_grade": class_grade,
                "board": board,
                "subjects": _parse_subjects(subjects_raw),
                "enquiry_source": "web_form",
                "whatsapp_consent": False,
                "notes": f"Synced from Railway enquiry {enq_id or remote_id} (status: {enq_status or 'Pending'})",
            }
        )
        local_enq = local_res["enquiry"]
        contact_display_name = format_google_contact_name(
            local_enq["student_name"],
            class_board=class_board_raw,
            subjects=subjects_raw,
            academic_year_from=academic_year_from,
            academic_year_to=academic_year_to,
            batch=batch,
        )
        try:
            contact_res = await gc.sync_contact(
                name=contact_display_name,
                raw_phone=local_enq["parent_phone"],
                enquiry_id=local_enq["id"],
            )
            contact_status = contact_res.get("status", "Saved")
        except Exception as c_exc:
            contact_status = f"Failed: {str(c_exc)[:120]}"

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO railway_enquiry_sync_seen (remote_id, remote_enq_id, local_enquiry_id, contact_sync_status)
                    VALUES (%s, %s, %s::uuid, %s)
                    ON CONFLICT (remote_id) DO NOTHING
                    """,
                    (int(remote_id), enq_id, local_enq["id"], contact_status),
                )
                cur.execute(
                    """
                    UPDATE railway_enquiry_sync_state
                    SET last_synced_id = GREATEST(last_synced_id, %s),
                        synced_count = synced_count + 1
                    WHERE id = 1
                    """,
                    (int(remote_id),),
                )
        processed += 1

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE railway_enquiry_sync_state
                SET last_run_at = NOW(), last_status = 'OK', last_error = NULL
                WHERE id = 1
                """
            )
    return {"status": "ok", "new_enquiries": processed, "skipped_duplicates": skipped}


async def railway_sync_loop() -> None:
    """Background 60-second polling loop (only active when GENIECAMPUS_READONLY_SYNC_ENABLED=true)."""
    settings = get_settings()
    interval = max(15, int(settings.geniecampus_readonly_sync_interval_seconds or 60))
    while True:
        try:
            if get_settings().geniecampus_readonly_sync_enabled:
                await sync_new_enquiries()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Unhandled error in railway_sync_loop: %s", exc)
        await asyncio.sleep(interval)
