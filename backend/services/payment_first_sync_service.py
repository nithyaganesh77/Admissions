"""
Payment-First Automation Service (Railway PostgreSQL Read-Only).
- Uses public.students joined with public.fees (students.roll_no = fees.roll_no) as the sole payment source.
- Automation starts ONLY after a positive fees.fee_paid increase is detected.
- Ignores unpaid students (fee_paid <= 0) and historical baseline fees.
- Execution order per detected fee_paid increase:
  1. Retrieve student, fee, and subject details from Railway (read-only).
  2. Add or update student in the local dashboard (agreed fee, paid amount, pending balance, next_due).
  3. Generate downloadable DocuMind payment acknowledgement using persistent local event ID (FEE-ACK-...).
  4. Save Google Contact (StudentName Board ClassSubject Batch) ONLY after document generation succeeds.
  5. Send WhatsApp class_group_invitation once on first qualifying payment (subject to consent & flags).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
import psycopg

from api.config import get_settings
from api.db import get_db_conn
from api.security import normalize_indian_phone
from integrations.documind import DocuMindClient
from integrations.google_contacts import GoogleContactsClient, format_google_contact_name
from integrations.whatsapp import WhatsAppClient
from api.security import generate_activation_token, mask_phone, sanitize_text
from services.admission_service import confirm_admission_and_first_payment, record_subsequent_installment
from services.billing_queue_service import enqueue_failed_receipt
from services.group_directory_service import normalize_board_name, resolve_batch_label

_IST = timezone(timedelta(hours=5, minutes=30))
_SYNTHETIC_ROLL_PREFIXES = ("IA-TEST", "IA-DUMMY", "IA-DMVERIFY", "IA-SIM", "IA-PR-", "PYTEST", "IA-HIST-", "IA-PDFTEST", "IA64278", "IA74278")


def _format_observed_detection_ist() -> str:
    """Return a clean observed payment detection timestamp in IST (never claims an unverified transaction date)."""
    return datetime.now(_IST).strftime("%Y-%m-%d %H:%M IST")


def _is_synthetic_roll(roll_no: str | None) -> bool:
    return str(roll_no or "").strip().upper().startswith(_SYNTHETIC_ROLL_PREFIXES)

logger = logging.getLogger(__name__)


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


def _safe_optional_phone(raw: str | None) -> str | None:
    if not raw or not str(raw).strip():
        return None
    try:
        return normalize_indian_phone(raw)
    except ValueError:
        return None


def get_payment_sync_state() -> dict[str, Any]:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT source_db, baseline_initialized, baseline_max_payment_id,
                       baseline_payment_count, baseline_initialized_at,
                       last_synced_payment_id, synced_count, last_run_at, last_status, last_error,
                       baseline_max_fee_id, last_synced_fee_id,
                       historical_baseline_captured, historical_baseline_count, production_activation_at
                FROM payment_first_sync_state
                WHERE id = 1
                """
            )
            row = cur.fetchone()
    return dict(row) if row else {
        "baseline_initialized": False,
        "last_synced_payment_id": 0,
        "synced_count": 0,
        "baseline_max_fee_id": 191,
        "last_synced_fee_id": 191,
        "historical_baseline_captured": False,
        "historical_baseline_count": 0,
        "production_activation_at": None,
    }


def is_historical_student(roll_no: str | None) -> bool:
    """
    Return True if roll_no is classified as a historical student (in historical_student_baseline
    or students.is_historical = TRUE). Fail closed (True) if roll_no is empty.
    """
    clean = str(roll_no or "").strip()
    if not clean:
        return True
    try:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT 1 FROM historical_student_baseline WHERE roll_no = %s
                    UNION ALL
                    SELECT 1 FROM students WHERE ia_number = %s AND is_historical = TRUE
                    LIMIT 1
                    """,
                    (clean, clean),
                )
                return cur.fetchone() is not None
    except Exception:
        return True


def is_student_archived(roll_no: str | None) -> bool:
    """Return True if roll_no has been soft-deleted/archived by an administrator."""
    clean = str(roll_no or "").strip()
    if not clean:
        return False
    try:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM students WHERE ia_number = %s AND COALESCE(is_archived, FALSE) = TRUE LIMIT 1",
                    (clean,),
                )
                return cur.fetchone() is not None
    except Exception:
        return False


def is_historical_phone(raw_phone: str | None) -> bool:
    """
    Return True if raw_phone matches any historical student's parent_phone
    (in historical_student_baseline or students.is_historical = TRUE).
    Fail closed (True) on empty/short input or DB error.
    """
    digits = re.sub(r"\D", "", str(raw_phone or "").strip())
    if len(digits) < 10:
        return True
    last10 = digits[-10:]
    try:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT 1 FROM students s
                    WHERE RIGHT(REGEXP_REPLACE(COALESCE(s.parent_phone, ''), '[^0-9]', '', 'g'), 10) = %s
                      AND (
                          s.is_historical = TRUE
                          OR EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)
                      )
                    LIMIT 1
                    """,
                    (last10,),
                )
                return cur.fetchone() is not None
    except Exception:
        return True


def is_student_archived(roll_no: str | None) -> bool:
    """Return True if roll_no has been soft-deleted/archived by an administrator."""
    clean = str(roll_no or "").strip()
    if not clean:
        return False
    try:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM students WHERE ia_number = %s AND COALESCE(is_archived, FALSE) = TRUE LIMIT 1",
                    (clean,),
                )
                return cur.fetchone() is not None
    except Exception:
        return False


def get_historical_baseline_entry(roll_no: str) -> dict[str, Any] | None:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT roll_no, remote_fee_id, baseline_fee_paid::float AS baseline_fee_paid, baseline_total_fee::float AS baseline_total_fee, captured_at FROM historical_student_baseline WHERE roll_no = %s LIMIT 1",
                (roll_no,),
            )
            return cur.fetchone()


def capture_historical_baseline(conn_factory: Callable[[], Any] | None = None) -> dict[str, Any]:
    """
    Capture the minimum durable exclusion baseline of all existing GenieCampus students
    immediately before production cutover so historical students are permanently ignored
    (never imported, synchronized, tracked, or automated even on new payments).
    """
    factory = conn_factory or _open_railway_readonly_conn
    with factory() as rconn:
        with rconn.cursor() as rcur:
            rcur.execute(
                """
                SELECT s.roll_no, f.id AS fee_id, COALESCE(f.fee_paid, 0) AS fee_paid, COALESCE(f.total_fee, 0) AS total_fee
                FROM public.students s
                LEFT JOIN public.fees f ON f.roll_no = s.roll_no
                ORDER BY s.roll_no ASC
                """
            )
            rows = rcur.fetchall()

    inserted = 0
    max_fee_id = 0
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            for r_no, f_id, f_paid, f_tot in rows:
                if f_id is not None:
                    max_fee_id = max(max_fee_id, int(f_id))
                cur.execute(
                    """
                    INSERT INTO historical_student_baseline (roll_no, remote_fee_id, baseline_fee_paid, baseline_total_fee)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (roll_no) DO NOTHING
                    RETURNING roll_no
                    """,
                    (str(r_no), int(f_id) if f_id is not None else None, float(f_paid or 0), float(f_tot or 0)),
                )
                if cur.fetchone():
                    inserted += 1
                cur.execute(
                    """
                    UPDATE students
                    SET is_historical = TRUE,
                        historical_classified_at = COALESCE(historical_classified_at, NOW())
                    WHERE ia_number = %s AND is_historical = FALSE
                    """,
                    (str(r_no),),
                )
            cur.execute("SELECT COUNT(*) AS cnt FROM historical_student_baseline")
            total_hist = int(cur.fetchone()["cnt"])
            cur.execute(
                """
                UPDATE payment_first_sync_state
                SET historical_baseline_captured = TRUE,
                    historical_baseline_count = %s,
                    baseline_max_fee_id = CASE WHEN %s > 0 THEN %s ELSE baseline_max_fee_id END,
                    last_synced_fee_id = CASE WHEN %s > 0 THEN %s ELSE last_synced_fee_id END,
                    production_activation_at = COALESCE(production_activation_at, NOW())
                WHERE id = 1
                """,
                (total_hist, max_fee_id, max_fee_id, max_fee_id, max_fee_id),
            )
    return {
        "status": "baseline_captured",
        "newly_captured": inserted,
        "total_historical_students": total_hist,
        "max_fee_id": max_fee_id,
    }


def initialize_payment_baseline(conn_factory: Callable[[], Any] | None = None) -> dict[str, Any]:
    state = get_payment_sync_state()
    if state.get("baseline_initialized"):
        return {"status": "already_initialized", **state}

    factory = conn_factory or _open_railway_readonly_conn
    try:
        with factory() as rconn:
            with rconn.cursor() as rcur:
                rcur.execute("SELECT COALESCE(MAX(id), 0), COUNT(*) FROM public.fees WHERE fee_paid > 0;")
                max_fid, total_cnt = rcur.fetchone()

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE payment_first_sync_state
                    SET baseline_initialized = TRUE,
                        baseline_max_fee_id = %s,
                        baseline_payment_count = %s,
                        baseline_initialized_at = NOW(),
                        last_synced_fee_id = %s,
                        last_run_at = NOW(),
                        last_status = 'Baseline Recorded',
                        last_error = NULL
                    WHERE id = 1
                    """,
                    (int(max_fid or 0), int(total_cnt or 0), int(max_fid or 0)),
                )
        return {
            "status": "baseline_recorded",
            "baseline_max_fee_id": int(max_fid or 0),
            "baseline_payment_count": int(total_cnt or 0),
            "last_synced_payment_id": int(max_pid or 0),
        }
    except Exception as exc:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE payment_first_sync_state SET last_run_at = NOW(), last_status = 'Failed', last_error = %s WHERE id = 1",
                    (str(exc)[:500],),
                )
        return {"status": "failed", "error": str(exc)}


def upsert_paid_student_pending_verification(
    *,
    fee_id: int,
    roll_no: str,
    student_name: str,
    parent_name: str,
    raw_phone: str,
    secondary_contact: str | None,
    class_grade: str,
    board: str,
    subjects: list[str],
    total_fee: float,
    fee_paid: float,
    next_due: str | None,
) -> dict[str, Any]:
    """
    Add or update a paid student (fees.fee_paid > 0) in the dashboard without
    fabricating a payments transaction row or DocuMind receipt.
    """
    parent_phone = normalize_indian_phone(raw_phone)
    student_phone = _safe_optional_phone(secondary_contact)
    if student_phone == parent_phone:
        student_phone = None
    agreed = max(float(total_fee or fee_paid), 0.0)
    paid = max(float(fee_paid or 0.0), 0.0)
    balance = max(agreed - paid, 0.0)
    pay_status = "Paid" if balance <= 0 else "Partial"
    due_val = None if balance <= 0 else next_due
    pending_msg = "Payment recorded — receipt pending verification"
    clean_subs = [sanitize_text(s) for s in (subjects or []) if s]

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT consent_granted, opt_out
                FROM whatsapp_consent_records
                WHERE RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10)
                    = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                LIMIT 1
                """,
                (parent_phone,),
            )
            consent_rec = cur.fetchone()
            authoritative_consent = bool(consent_rec and consent_rec.get("consent_granted") and not consent_rec.get("opt_out"))

            cur.execute("SELECT id, documind_receipt_no, whatsapp_consent FROM students WHERE ia_number = %s LIMIT 1", (roll_no,))
            existing = cur.fetchone()
            if existing:
                effective_existing_consent = (
                    authoritative_consent
                    if consent_rec is not None
                    else bool(existing.get("whatsapp_consent"))
                )
                cur.execute(
                    """
                    UPDATE students
                    SET agreed_fee = %s,
                        paid_amount = %s,
                        payment_status = %s,
                        next_due_date = %s,
                        onboarding_status = %s,
                        whatsapp_consent = %s,
                        updated_at = NOW()
                    WHERE ia_number = %s
                    RETURNING ia_number, agreed_fee, paid_amount, balance_fee, payment_status, next_due_date, onboarding_status
                    """,
                    (agreed, paid, pay_status, due_val, pending_msg, effective_existing_consent, roll_no),
                )
                return dict(cur.fetchone())

            _raw_tok, tok_hash, tok_exp = generate_activation_token(24)
            cur.execute(
                """
                INSERT INTO students (
                    ia_number, student_name, parent_name, parent_phone, student_phone,
                    class_grade, board, subjects, gross_fee, agreed_fee, paid_amount,
                    total_terms, next_due_date, admission_status, payment_status,
                    onboarding_status, whatsapp_consent, idempotency_key,
                    activation_token_hash, activation_token_expires_at
                )
                VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s,
                    3, %s, 'Converted', %s,
                    %s, %s, %s,
                    %s, %s
                )
                RETURNING ia_number, agreed_fee, paid_amount, balance_fee, payment_status, next_due_date, onboarding_status
                """,
                (
                    roll_no,
                    sanitize_text(student_name) or "Student",
                    sanitize_text(parent_name) or "Parent",
                    parent_phone,
                    student_phone,
                    sanitize_text(class_grade) or "10",
                    sanitize_text(board) or "CBSE",
                    clean_subs,
                    agreed,
                    agreed,
                    paid,
                    due_val,
                    pay_status,
                    pending_msg,
                    authoritative_consent,
                    f"GC-FEE-{fee_id}",
                    tok_hash,
                    tok_exp,
                ),
            )
            return dict(cur.fetchone())


async def sync_confirmed_payments(
    conn_factory: Callable[[], Any] | None = None,
    documind_client: DocuMindClient | None = None,
    contacts_client: GoogleContactsClient | None = None,
    whatsapp_client: WhatsAppClient | None = None,
) -> dict[str, Any]:
    state = get_payment_sync_state()
    if not state.get("historical_baseline_captured"):
        return {
            "status": "baseline_required",
            "new_payments": 0,
            "error": "Final historical cutover baseline must be captured before payment polling.",
        }

    if not state.get("baseline_initialized"):
        base_res = initialize_payment_baseline(conn_factory=conn_factory)
        if base_res.get("status") == "failed":
            return base_res
        return {"status": "baseline_recorded", "new_payments": 0, **base_res}

    factory = conn_factory or _open_railway_readonly_conn
    dm = documind_client or DocuMindClient()
    gc = contacts_client or GoogleContactsClient()
    wa = whatsapp_client or WhatsAppClient()

    try:
        with factory() as rconn:
            with rconn.cursor() as rcur:
                # Sole payment source: students JOIN fees for all positive fee_paid rows.
                # Avoids watermark blind spots and delayed first-payment misses.
                rcur.execute(
                    """
                    SELECT f.id, s.roll_no, f.total_fee, f.fee_paid, f.next_due,
                           s.name, s.class, s.board, s.phone, s.parent_name, s.secondary_contact,
                           s.batch, s.academic_year_from, s.academic_year_to
                    FROM public.students s
                    JOIN public.fees f ON f.roll_no = s.roll_no
                    WHERE COALESCE(f.fee_paid, 0) > 0
                    ORDER BY f.id ASC
                    """
                )
                fee_rows = rcur.fetchall()

                fee_subjects_by_roll: dict[str, list[str]] = {}
                for frow in fee_rows:
                    r_no = frow[1]
                    if r_no not in fee_subjects_by_roll:
                        rcur.execute(
                            """
                            SELECT sub.subject_name
                            FROM public.student_subjects ss
                            JOIN public.subjects sub ON sub.subject_id = ss.subject_id
                            WHERE ss.roll_no = %s
                            ORDER BY sub.subject_name
                            """,
                            (r_no,),
                        )
                        fee_subjects_by_roll[r_no] = [x[0] for x in rcur.fetchall() if x and x[0]]
    except Exception as exc:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE payment_first_sync_state SET last_run_at = NOW(), last_status = 'Failed', last_error = %s WHERE id = 1",
                    (str(exc)[:500],),
                )
        logger.warning("Railway payment-first poll failed: %s", exc)
        return {"status": "failed", "error": str(exc), "new_payments": 0}

    settings = get_settings()
    test_only = bool(settings.geniecampus_payment_test_only)
    allowed_rolls = {x.strip() for x in (settings.geniecampus_payment_allowed_roll_nos or "").split(",") if x.strip()}

    processed = 0
    skipped = 0
    skipped_unapproved = 0
    skipped_historical = 0
    skipped_archived = 0
    unchanged_fees = 0
    flagged_decreased_fees: list[dict[str, Any]] = []
    flagged_overpaid_fees: list[dict[str, Any]] = []
    row_errors: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []

    def _bump_fee_watermark(fee_id_val: int, roll_val: str) -> None:
        if not _is_synthetic_roll(roll_val) and fee_id_val < 1_000_000:
            with get_db_conn() as wconn:
                with wconn.cursor() as wcur:
                    wcur.execute(
                        "UPDATE payment_first_sync_state SET last_synced_fee_id = GREATEST(last_synced_fee_id, %s) WHERE id = 1",
                        (fee_id_val,),
                    )

    # Sole detection phase: fees.fee_paid (students.roll_no = fees.roll_no) — strictly post-cutover new students ONLY
    for frow in fee_rows:
        fid, r_no, f_total, f_paid, f_due, s_name, s_cls, s_brd, s_phone, s_pname, s_sec, batch, year_from, year_to = frow
        fid = int(fid)
        r_no_str = str(r_no).strip()

        if test_only and (r_no_str not in allowed_rolls):
            skipped_unapproved += 1
            continue

        # Strict Historical Exclusion: NEVER import, update, track, or automate historical students,
        # even when an existing historical student makes a new payment after cutover.
        if is_historical_student(r_no_str):
            skipped_historical += 1
            continue

        curr_paid = int(f_paid or 0)
        tot_fee_int = int(f_total) if f_total is not None and int(f_total) > 0 else curr_paid
        if curr_paid <= 0:
            unchanged_fees += 1
            continue

        try:
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT fee_paid, previous_fee_paid, total_fee, last_delta, receipt_verification_status FROM payment_first_fee_seen WHERE remote_fee_id = %s",
                        (fid,),
                    )
                    seen_fee = cur.fetchone()

            prev_paid = int(seen_fee["fee_paid"]) if seen_fee else 0
            seen_status = str((seen_fee or {}).get("receipt_verification_status") or "")
            was_pending_fp_block = bool(
                seen_fee
                and seen_status == "Payment recorded — receipt pending verification"
            )

            # Case: Overpayment / total_fee anomaly (fee_paid > total_fee in GenieCampus) -> flag safely without blocking other students
            if tot_fee_int > 0 and curr_paid > tot_fee_int:
                over_delta = curr_paid - prev_paid
                over_msg = "Manual Verification Required (Paid exceeds total_fee)"
                if (
                    seen_fee
                    and seen_status == over_msg
                    and int(seen_fee.get("total_fee") or 0) == tot_fee_int
                    and int(seen_fee.get("last_delta") or 0) == over_delta
                ):
                    _bump_fee_watermark(fid, r_no_str)
                    unchanged_fees += 1
                    continue

                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO payment_first_fee_seen (remote_fee_id, roll_no, fee_paid, previous_fee_paid, total_fee, last_delta, receipt_verification_status, updated_at)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                            ON CONFLICT (remote_fee_id) DO UPDATE
                                SET previous_fee_paid = EXCLUDED.previous_fee_paid,
                                    total_fee = EXCLUDED.total_fee,
                                    last_delta = EXCLUDED.last_delta,
                                    receipt_verification_status = EXCLUDED.receipt_verification_status,
                                    updated_at = NOW()
                            """,
                            (fid, r_no_str, prev_paid, prev_paid, tot_fee_int, over_delta, over_msg),
                        )
                        cur.execute(
                            """
                            INSERT INTO automation_logs (workflow_name, ia_number, status, error_message, metadata)
                            VALUES ('payment_first_fee_sync', %s, 'error', %s, %s::jsonb)
                            """,
                            (
                                r_no_str,
                                f"Skipped fee_id={fid}: fee_paid ({curr_paid}) exceeds total_fee ({tot_fee_int}).",
                                json.dumps({"fee_id": fid, "fee_paid": curr_paid, "total_fee": tot_fee_int}),
                            ),
                        )
                _bump_fee_watermark(fid, r_no_str)
                flagged_overpaid_fees.append(
                    {
                        "fee_id": fid,
                        "ia_number": r_no_str,
                        "fee_paid": curr_paid,
                        "total_fee": tot_fee_int,
                        "status": over_msg,
                    }
                )
                continue

            # Case: Decreased fee_paid -> flag for manual verification
            if curr_paid < prev_paid:
                delta = curr_paid - prev_paid
                flag_msg = "Manual verification required — fee_paid decreased"
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO payment_first_fee_seen (remote_fee_id, roll_no, fee_paid, previous_fee_paid, total_fee, last_delta, receipt_verification_status, updated_at)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                            ON CONFLICT (remote_fee_id) DO UPDATE
                                SET last_delta = EXCLUDED.last_delta,
                                    receipt_verification_status = EXCLUDED.receipt_verification_status,
                                    updated_at = NOW()
                            """,
                            (fid, r_no_str, prev_paid, prev_paid, tot_fee_int, delta, "Manual Verification Required"),
                        )
                        cur.execute(
                            "UPDATE students SET onboarding_status = %s, updated_at = NOW() WHERE ia_number = %s",
                            (flag_msg, r_no_str),
                        )
                _bump_fee_watermark(fid, r_no_str)
                flagged_decreased_fees.append(
                    {
                        "fee_id": fid,
                        "ia_number": r_no_str,
                        "previous_fee_paid": prev_paid,
                        "current_fee_paid": curr_paid,
                        "delta": delta,
                        "status": "Manual Verification Required",
                    }
                )
                continue

            # Case: Unchanged fee_paid -> sync next_due_date if updated, no duplicate document/contact/WA
            if curr_paid == prev_paid and not was_pending_fp_block:
                due_val = f_due.isoformat() if hasattr(f_due, "isoformat") else (str(f_due) if f_due else None)
                bal_val = max(0, tot_fee_int - curr_paid)
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            UPDATE students
                            SET next_due_date = %s,
                                updated_at = CASE WHEN next_due_date IS DISTINCT FROM %s THEN NOW() ELSE updated_at END
                            WHERE ia_number = %s
                              AND next_due_date IS DISTINCT FROM %s
                            """,
                            (None if bal_val <= 0 else due_val, None if bal_val <= 0 else due_val, r_no_str, None if bal_val <= 0 else due_val),
                        )
                _bump_fee_watermark(fid, r_no_str)
                unchanged_fees += 1
                continue

            # Case: Positive fee_paid increase for a genuinely new post-cutover admission
            prev_for_ack = 0 if (curr_paid == prev_paid and was_pending_fp_block) else prev_paid
            new_payment_amt = curr_paid - prev_for_ack
            event_ref = f"FEE-ACK-{fid}-{prev_for_ack}-TO-{curr_paid}"
            subjects = fee_subjects_by_roll.get(r_no_str, [])
            class_grade = str(s_cls or "10").strip()
            board = str(s_brd or "CBSE").strip()
            agreed_fee_val = float(tot_fee_int)
            paid_amt_val = float(new_payment_amt)
            next_due_str = f_due.isoformat() if hasattr(f_due, "isoformat") else (str(f_due) if f_due else None)
            acad_year = resolve_batch_label(
                batch=batch,
                academic_year_from=year_from,
                academic_year_to=year_to,
            ) or None

            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM students WHERE ia_number = %s LIMIT 1", (r_no_str,))
                    existing_student = cur.fetchone()
                    cur.execute("SELECT COUNT(*) AS cnt FROM payments WHERE ia_number = %s", (r_no_str,))
                    existing_pay_cnt = int((cur.fetchone() or {}).get("cnt") or 0)
                    cur.execute("SELECT 1 FROM payments WHERE transaction_ref = %s LIMIT 1", (event_ref,))
                    event_already_recorded = cur.fetchone() is not None

            if event_already_recorded:
                _bump_fee_watermark(fid, r_no_str)
                skipped += 1
                continue

            if existing_student is not None and existing_student.get("is_archived"):
                _bump_fee_watermark(fid, r_no_str)
                skipped_archived += 1
                continue

            is_first_payment = existing_student is None or existing_pay_cnt == 0

            if existing_student is None:
                raw_parent_phone = str(s_phone or s_sec or "").strip()
                auth = resolve_whatsapp_authorization(
                    ia_number=r_no,
                    parent_phone=raw_parent_phone,
                    student_consent=False,
                )

                adm_res = confirm_admission_and_first_payment(
                    {
                        "ia_number": r_no,
                        "student_name": s_name or "Student",
                        "parent_name": s_pname or "Parent",
                        "parent_phone": raw_parent_phone,
                        "student_phone": _safe_optional_phone(s_sec),
                        "class_grade": class_grade,
                        "board": board,
                        "subjects": subjects,
                        "agreed_fee": agreed_fee_val,
                        "paid_amount": float(curr_paid),
                        "total_terms": 3,
                        "next_due_date": next_due_str,
                        "transaction_ref": event_ref,
                        "idempotency_key": event_ref,
                        "payment_method": "Cumulative Fee Sync",
                        "admission_status": "Converted",
                        "payment_verified": True,
                        "whatsapp_consent": auth["eligible"],
                    }
                )
                student_row = adm_res["student"]
                idempotent_pay = adm_res["idempotent_replay"]
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        if acad_year:
                            cur.execute(
                                """
                                UPDATE students
                                SET academic_year = %s,
                                    whatsapp_auth_source = %s,
                                    whatsapp_auth_reason = %s
                                WHERE ia_number = %s
                                RETURNING *
                                """,
                                (acad_year, auth["source"], auth["reason"], r_no),
                            )
                        else:
                            cur.execute(
                                """
                                UPDATE students
                                SET whatsapp_auth_source = %s,
                                    whatsapp_auth_reason = %s
                                WHERE ia_number = %s
                                RETURNING *
                                """,
                                (auth["source"], auth["reason"], r_no),
                            )
                        updated_stu = cur.fetchone()
                        if updated_stu:
                            student_row = updated_stu
                        cur.execute(
                            "UPDATE payments SET notes = %s WHERE transaction_ref = %s",
                            ("Payment Acknowledgement (Cumulative Fee Sync)", event_ref),
                        )
            else:
                auth = resolve_whatsapp_authorization(
                    ia_number=r_no,
                    parent_phone=existing_student["parent_phone"],
                    student_consent=existing_student.get("whatsapp_consent"),
                )
                new_bal = max(agreed_fee_val - float(curr_paid), 0.0)
                new_pstat = "Paid" if new_bal <= 0 else "Partial"
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO payments (
                                student_id, ia_number, installment_no, amount, payment_method,
                                transaction_ref, verified, notes
                            )
                            VALUES (%s, %s, %s, %s, 'Cumulative Fee Sync', %s, TRUE, %s)
                            ON CONFLICT (transaction_ref) DO NOTHING
                            """,
                            (
                                existing_student["id"],
                                r_no,
                                existing_pay_cnt + 1,
                                paid_amt_val,
                                event_ref,
                                "Payment Acknowledgement (Cumulative Fee Sync)",
                            ),
                        )
                        cur.execute(
                            """
                            UPDATE students
                            SET agreed_fee = %s,
                                paid_amount = %s,
                                payment_status = %s,
                                next_due_date = %s,
                                academic_year = COALESCE(%s, academic_year),
                                whatsapp_consent = %s,
                                whatsapp_auth_source = %s,
                                whatsapp_auth_reason = %s,
                                onboarding_status = 'Completed',
                                updated_at = NOW()
                            WHERE ia_number = %s
                            RETURNING *
                            """,
                            (
                                agreed_fee_val,
                                float(curr_paid),
                                new_pstat,
                                None if new_bal <= 0 else next_due_str,
                                acad_year,
                                auth["eligible"],
                                auth["source"],
                                auth["reason"],
                                r_no,
                            ),
                        )
                        student_row = cur.fetchone()
                idempotent_pay = False

            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) AS cnt FROM payments WHERE ia_number = %s", (student_row["ia_number"],))
                    inst_no = int((cur.fetchone() or {}).get("cnt") or 1)

            balance_val = float(
                student_row["balance_fee"]
                if student_row.get("balance_fee") is not None
                else max(float(student_row["agreed_fee"]) - float(student_row["paid_amount"]), 0.0)
            )

            # Generate downloadable DocuMind payment acknowledgement using persistent local event ID
            doc_id = ""
            receipt_no = ""
            pdf_url = ""
            receipt_ok = False
            if not idempotent_pay:
                try:
                    dm_resp = await dm.create_receipt(
                        {
                            "ia_number": student_row["ia_number"],
                            "roll_number": student_row["ia_number"],
                            "student_name": student_row["student_name"],
                            "customer_name": student_row["parent_name"],
                            "parent_phone": student_row["parent_phone"],
                            "class_board": f"Class {student_row['class_grade']} - {student_row['board']}",
                            "board": board,
                            "class": class_grade,
                            "subjects": ", ".join(subjects) if subjects else None,
                            "academic_year": acad_year,
                            "agreed_fee": float(student_row["agreed_fee"]),
                            "previously_paid_amount": float(prev_for_ack),
                            "newly_detected_payment_amount": paid_amt_val,
                            "cumulative_paid_amount": float(curr_paid),
                            "pending_balance": balance_val,
                            "amount_paid": paid_amt_val,
                            "total_paid_amount": float(student_row["paid_amount"]),
                            "balance_fee": balance_val,
                            "installment_number": inst_no,
                            "automation_event_id": event_ref,
                            "idempotency_key": event_ref,
                            "payment_detection_timestamp": _format_observed_detection_ist(),
                            "verification_status": "Cumulative Fee Sync",
                            "document_type": "PAYMENT_ACKNOWLEDGEMENT",
                            "next_due_date": next_due_str,
                        }
                    )
                    doc_id = str(dm_resp.get("document_id") or "")
                    receipt_no = str(
                        dm_resp.get("receipt_number")
                        or dm_resp.get("receipt_no")
                        or dm_resp.get("invoice_number")
                        or ""
                    )
                    pdf_url = str(dm_resp.get("receipt_pdf_url") or dm_resp.get("invoice_pdf_url") or "")
                    receipt_ok = bool(doc_id or receipt_no)
                    if receipt_ok:
                        with get_db_conn() as conn:
                            with conn.cursor() as cur:
                                cur.execute(
                                    """
                                    UPDATE payments
                                    SET documind_document_id = %s,
                                        documind_receipt_no = %s,
                                        receipt_pdf_url = %s
                                    WHERE transaction_ref = %s
                                    """,
                                    (doc_id or None, receipt_no or None, pdf_url or None, event_ref),
                                )
                                cur.execute(
                                    """
                                    UPDATE students
                                    SET documind_document_id = %s,
                                        documind_receipt_no = %s,
                                        receipt_pdf_url = %s,
                                        onboarding_status = 'Completed',
                                        updated_at = NOW()
                                    WHERE ia_number = %s
                                    """,
                                    (doc_id or None, receipt_no or None, pdf_url or None, student_row["ia_number"]),
                                )
                except Exception as dm_exc:
                    enqueue_failed_receipt(
                        ia_number=student_row["ia_number"],
                        customer_name=student_row["parent_name"],
                        customer_phone=student_row["parent_phone"],
                        amount_paid=paid_amt_val,
                        agreed_fee=float(student_row["agreed_fee"]),
                        balance_fee=balance_val,
                        total_terms=int(student_row.get("total_terms") or 3),
                        transaction_ref=event_ref,
                        installment_number=inst_no,
                        error=dm_exc,
                    )

            ack_status = "Acknowledgement Issued" if receipt_ok else "Acknowledgement Queued (Retry Pending)"
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO payment_first_fee_seen (
                            remote_fee_id, roll_no, fee_paid, previous_fee_paid, total_fee,
                            last_delta, receipt_verification_status, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                        ON CONFLICT (remote_fee_id) DO UPDATE
                            SET fee_paid = EXCLUDED.fee_paid,
                                previous_fee_paid = EXCLUDED.previous_fee_paid,
                                total_fee = EXCLUDED.total_fee,
                                last_delta = EXCLUDED.last_delta,
                                receipt_verification_status = EXCLUDED.receipt_verification_status,
                                updated_at = NOW()
                        """,
                        (fid, r_no, curr_paid, prev_for_ack, tot_fee_int, new_payment_amt, ack_status),
                    )

            if receipt_ok:
                contact_status, wa_pdf_status, wa_status = await _complete_post_receipt_onboarding_with_pdf(
                    student_row=student_row,
                    subjects=subjects,
                    year_from=year_from,
                    year_to=year_to,
                    batch=batch,
                    is_first_payment=is_first_payment,
                    doc_id=doc_id,
                    receipt_no=receipt_no,
                    event_ref=event_ref,
                    payment_amount=paid_amt_val,
                    balance_fee=balance_val,
                    next_due_date=next_due_str,
                    documind_client=dm,
                    contacts_client=gc,
                    whatsapp_client=wa,
                )
            else:
                contact_status = "Held (Acknowledgement Pending)"
                wa_pdf_status = "held_acknowledgement_pending"
                wa_status = "held_acknowledgement_pending" if is_first_payment else "skipped_subsequent_payment"

            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE payment_first_sync_state SET synced_count = synced_count + 1 WHERE id = 1"
                    )
            _bump_fee_watermark(fid, r_no_str)

            processed += 1
            results.append(
                {
                    "fee_id": fid,
                    "ia_number": student_row["ia_number"],
                    "event_ref": event_ref,
                    "is_first_payment": is_first_payment,
                    "new_payment": new_payment_amt,
                    "receipt_no": receipt_no or None,
                    "contact_sync_status": contact_status,
                    "whatsapp_pdf_status": wa_pdf_status,
                    "whatsapp_invite_status": wa_status,
                    "balance_fee": balance_val,
                }
            )
        except Exception as row_exc:
            logger.exception("Payment sync row error for roll_no=%s fee_id=%s: %s", r_no_str, fid, row_exc)
            row_errors.append({"fee_id": fid, "ia_number": r_no_str, "error": str(row_exc)[:240]})
            try:
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO automation_logs (workflow_name, ia_number, status, error_message, metadata)
                            VALUES ('payment_first_fee_sync', %s, 'error', %s, %s::jsonb)
                            """,
                            (r_no_str, str(row_exc)[:500], json.dumps({"fee_id": fid})),
                        )
            except Exception as log_exc:
                logger.warning("Failed to persist payment sync row error log for %s: %s", r_no_str, log_exc)
            continue

    sync_status_val = "PARTIAL_ERROR" if row_errors else "OK"
    sync_err_val = "; ".join(f"{e['ia_number']}: {e['error']}" for e in row_errors)[:500] if row_errors else None
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE payment_first_sync_state SET last_run_at = NOW(), last_status = %s, last_error = %s WHERE id = 1",
                (sync_status_val, sync_err_val),
            )

    retried_contacts = await retry_failed_google_contacts(
        contacts_client=gc,
        whatsapp_client=wa,
        test_only=test_only,
        allowed_rolls=allowed_rolls,
    )
    return {
        "status": "partial_error" if row_errors else "ok",
        "test_only": test_only,
        "new_payments": processed,
        "skipped_duplicates": skipped,
        "skipped_unapproved": skipped_unapproved,
        "skipped_historical": skipped_historical,
        "skipped_archived": skipped_archived,
        "unchanged_fees": unchanged_fees,
        "flagged_decreased_fees": flagged_decreased_fees,
        "flagged_overpaid_fees": flagged_overpaid_fees,
        "row_errors": row_errors,
        "retried_contacts": retried_contacts,
        "results": results,
    }


async def retry_failed_google_contacts(
    *,
    contacts_client: GoogleContactsClient | None = None,
    whatsapp_client: WhatsAppClient | None = None,
    test_only: bool = True,
    allowed_rolls: set[str] | None = None,
) -> list[dict[str, Any]]:
    """
    Automatically retry failed OR Stage-3-held Google Contact syncs ONLY for eligible
    non-historical post-cutover students (bounded retry limit = 5 with exponential backoff).
    When a contact succeeds, automatically triggers any held one-time class_group_invitation.
    """
    gc = contacts_client or GoogleContactsClient()
    wa = whatsapp_client or WhatsAppClient()
    retried: list[dict[str, Any]] = []
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT s.*, gc.phone AS sync_phone, gc.contact_name, gc.sync_status AS current_sync_status
                FROM google_contacts_sync gc
                JOIN students s
                  ON RIGHT(REGEXP_REPLACE(s.parent_phone, '[^0-9]', '', 'g'), 10)
                   = RIGHT(REGEXP_REPLACE(gc.phone, '[^0-9]', '', 'g'), 10)
                WHERE gc.sync_status IN ('Failed', 'Held (Stage 3 Pending)')
                  AND s.documind_receipt_no IS NOT NULL
                  AND s.demo_run_id IS NULL
                  AND COALESCE(s.is_archived, FALSE) = FALSE
                  AND COALESCE(s.is_historical, FALSE) = FALSE
                  AND NOT EXISTS (
                      SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number
                  )
                  AND (
                      gc.sync_status = 'Held (Stage 3 Pending)'
                      OR (
                          s.contact_retry_count < 5
                          AND (
                              s.contact_last_retry_at IS NULL
                              OR s.contact_last_retry_at <= NOW() - (INTERVAL '1 minute' * POWER(2, LEAST(s.contact_retry_count, 4)))
                          )
                      )
                  )
                ORDER BY gc.synced_at ASC
                LIMIT 10
                """
            )
            failed_rows = cur.fetchall()

    for row in failed_rows:
        ia_num = row["ia_number"]
        if test_only and allowed_rolls is not None and ia_num not in allowed_rolls:
            continue
        if (not test_only) and (not get_settings().google_contacts_production_enabled):
            continue
        if is_historical_student(ia_num):
            continue
        if row.get("is_archived") or is_student_archived(ia_num):
            continue

        is_stage_hold = row.get("current_sync_status") == "Held (Stage 3 Pending)"
        if not is_stage_hold:
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE students SET contact_retry_count = contact_retry_count + 1, contact_last_retry_at = NOW() WHERE ia_number = %s",
                        (ia_num,),
                    )
        try:
            res = await gc.sync_contact(name=row["contact_name"], raw_phone=row["sync_phone"])
            c_status = str(res.get("status") or "Saved")
            invite_status = None
            if not c_status.startswith(("Failed", "Held", "Not Applicable")):
                # Automatically complete any held one-time class_group_invitation after contact sync succeeds
                _, _, invite_status = await _complete_post_receipt_onboarding_with_pdf(
                    student_row=dict(row),
                    subjects=row.get("subjects") or [],
                    year_from=None,
                    year_to=None,
                    batch=row.get("academic_year"),
                    is_first_payment=True,
                    doc_id=None,
                    receipt_no=None,
                    event_ref=None,
                    contacts_client=gc,
                    whatsapp_client=wa,
                )
            retried.append({
                "ia_number": ia_num,
                "status": c_status,
                "resource_name": res.get("resource_name"),
                "whatsapp_invite_status": invite_status,
            })
        except Exception as exc:
            if is_stage_hold:
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "UPDATE google_contacts_sync SET sync_status = 'Failed', synced_at = NOW() WHERE phone = %s",
                            (row["sync_phone"],),
                        )
                        cur.execute(
                            "UPDATE students SET contact_retry_count = contact_retry_count + 1, contact_last_retry_at = NOW() WHERE ia_number = %s",
                            (ia_num,),
                        )
            retried.append({"ia_number": ia_num, "status": "Failed", "error": str(exc)[:120]})
    return retried


def get_whatsapp_consent_policy() -> dict[str, Any]:
    """Return the persistent administrator-approved admission WhatsApp consent policy (without fabricating student records)."""
    try:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT in_person_policy_enabled, policy_mode, approved_by, approved_at, policy_note, updated_at
                    FROM whatsapp_consent_policy
                    WHERE id = 1
                    LIMIT 1
                    """
                )
                row = cur.fetchone()
        if row:
            return dict(row)
    except Exception:
        pass
    return {
        "in_person_policy_enabled": False,
        "policy_mode": "explicit_record_only",
        "approved_by": None,
        "approved_at": None,
        "policy_note": "Explicit per-student or opt-in consent required unless admin approves documented in-person admission procedure",
        "updated_at": None,
    }


def resolve_whatsapp_authorization(
    *,
    ia_number: str | None = None,
    parent_phone: str | None = None,
    student_consent: Any = False,
    allow_policy: bool = True,
) -> dict[str, Any]:
    """
    Determine authoritative WhatsApp permission and record the exact authorization source
    without fabricating per-student consent rows in whatsapp_consent_records.
    Priority order:
      1. Historical baseline / archived exclusion (fail closed)
      2. Valid parent WhatsApp number check (fail closed if missing/invalid)
      3. Opt-out / parent declined record check (whatsapp_consent_records.opt_out ALWAYS blocks)
      4. Explicit per-phone consent record check
      5. Administrator-approved in-person admission SOP policy check
      6. Explicit student_consent fallback (non-fabricated)
      7. Otherwise hold safely and report exact reason
    """
    if ia_number and is_historical_student(ia_number):
        return {
            "eligible": False,
            "source": "blocked_historical",
            "reason": "Blocked by historical student exclusion baseline",
            "opt_out": False,
        }
    if ia_number and is_student_archived(ia_number):
        return {
            "eligible": False,
            "source": "blocked_archived",
            "reason": "Student record is archived",
            "opt_out": False,
        }

    raw_phone = str(parent_phone or "").strip()
    try:
        norm_phone = normalize_indian_phone(raw_phone)
    except ValueError:
        return {
            "eligible": False,
            "source": "held_invalid_phone",
            "reason": "Parent WhatsApp phone number is missing or invalid",
            "opt_out": False,
        }

    if is_historical_phone(norm_phone):
        return {
            "eligible": False,
            "source": "blocked_historical_phone",
            "reason": "Parent phone belongs to a historical baseline student",
            "opt_out": False,
        }

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT consent_granted, opt_out, consent_source
                FROM whatsapp_consent_records
                WHERE RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10)
                    = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                LIMIT 1
                """,
                (norm_phone,),
            )
            consent_rec = cur.fetchone()

    if consent_rec and consent_rec.get("opt_out"):
        src = str(consent_rec.get("consent_source") or "parent_opted_out")
        reason = (
            "Parent sent WhatsApp STOP / opt-out keyword"
            if src == "whatsapp_inbound_stop"
            else f"Parent declined permission or withdrew consent ({src})"
        )
        return {
            "eligible": False,
            "source": src,
            "reason": reason,
            "opt_out": True,
        }

    if consent_rec and consent_rec.get("consent_granted"):
        src = str(consent_rec.get("consent_source") or "explicit_consent_record")
        return {
            "eligible": True,
            "source": src,
            "reason": f"Explicit parent consent record verified ({src})",
            "opt_out": False,
        }

    if allow_policy:
        policy = get_whatsapp_consent_policy()
        if policy.get("in_person_policy_enabled") and policy.get("approved_by"):
            note = str(policy.get("policy_note") or "In-person parent permission collected prior to first payment entry").strip()
            return {
                "eligible": True,
                "source": "admission_policy_in_person_sop",
                "reason": f"Authorized via admin-approved in-person admission policy (approved by {policy['approved_by']}: {note})",
                "opt_out": False,
            }

    if bool(student_consent):
        return {
            "eligible": True,
            "source": "explicit_student_record",
            "reason": "Explicit permission recorded on student admission",
            "opt_out": False,
        }

    return {
        "eligible": False,
        "source": "held_no_authoritative_consent",
        "reason": "Held: Admin-approved in-person admission policy is not enabled and no individual consent record exists",
        "opt_out": False,
    }


def _resolve_effective_whatsapp_consent(parent_phone: str, student_consent: Any) -> bool:
    return bool(
        resolve_whatsapp_authorization(
            parent_phone=parent_phone,
            student_consent=student_consent,
        )["eligible"]
    )


async def _deliver_whatsapp_payment_acknowledgement(
    *,
    student_row: dict[str, Any],
    doc_id: str | None,
    receipt_no: str | None,
    event_ref: str,
    payment_amount: float,
    balance_fee: float,
    next_due_date: str | None,
    documind_client: DocuMindClient | None = None,
    whatsapp_client: WhatsAppClient | None = None,
) -> str:
    if is_historical_student(student_row.get("ia_number")):
        return "skipped_historical_student"
    if student_row.get("is_archived") or is_student_archived(student_row.get("ia_number")):
        return "skipped_student_archived"

    dm = documind_client or DocuMindClient()
    wa = whatsapp_client or WhatsAppClient()
    auth = resolve_whatsapp_authorization(
        ia_number=student_row.get("ia_number"),
        parent_phone=student_row.get("parent_phone"),
        student_consent=student_row.get("whatsapp_consent"),
    )
    effective_consent = auth["eligible"]

    try:
        if hasattr(dm, "download_document_pdf"):
            pdf_bytes = await dm.download_document_pdf(
                str(doc_id or receipt_no or event_ref),
                fallback_student={
                    "receipt_no": receipt_no or event_ref,
                    "ia_number": student_row["ia_number"],
                    "student_name": student_row["student_name"],
                    "parent_name": student_row["parent_name"],
                    "agreed_fee": float(student_row.get("agreed_fee") or 0),
                    "amount_paid": float(payment_amount),
                    "balance_fee": float(balance_fee),
                    "payment_date": datetime.now(timezone.utc).date().isoformat(),
                },
            )
        else:
            from services.mock_pdf import generate_mock_invoice_pdf

            pdf_bytes = generate_mock_invoice_pdf(
                invoice_number=str(receipt_no or event_ref),
                ia_number=str(student_row["ia_number"]),
                student_name=str(student_row["student_name"]),
                parent_name=str(student_row["parent_name"]),
                agreed_fee=float(student_row.get("agreed_fee") or 0),
                amount_paid=float(payment_amount),
                balance_fee=float(balance_fee),
                payment_date=datetime.now(timezone.utc).date().isoformat(),
            )
    except Exception as pdf_exc:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO automation_logs (workflow_name, ia_number, status, error_message)
                    VALUES ('whatsapp_pdf_download', %s, 'error', %s)
                    """,
                    (student_row["ia_number"], str(pdf_exc)[:300]),
                )
        return "failed_pdf_download"

    ack_ref = receipt_no or event_ref
    due_label = "Fully Paid" if float(balance_fee) <= 0 else (next_due_date or "To Be Scheduled")
    wa_resp = await wa.send_template_message(
        to_phone=student_row["parent_phone"],
        template_name="payment_acknowledgement",
        body_params=[
            student_row["parent_name"],
            ack_ref,
            student_row["student_name"],
            student_row["ia_number"],
            f"{float(payment_amount):,.2f}",
            f"{float(balance_fee):,.2f}",
            due_label,
        ],
        consent_granted=effective_consent,
        document_bytes=pdf_bytes,
        document_filename=f"{ack_ref}.pdf",
        document_id=str(doc_id) if doc_id else None,
        ia_number=student_row["ia_number"],
        idempotency_key=f"wa-ack:{student_row['ia_number']}:{event_ref}",
        authorization_source=auth["source"],
        authorization_reason=auth["reason"],
    )
    return str(wa_resp.get("status") or "skipped")


async def _complete_post_receipt_onboarding_with_pdf(
    *,
    student_row: dict[str, Any],
    subjects: list[str] | Any,
    year_from: str | None,
    year_to: str | None,
    batch: str | None,
    is_first_payment: bool,
    doc_id: str | None = None,
    receipt_no: str | None = None,
    event_ref: str | None = None,
    payment_amount: float = 0.0,
    balance_fee: float = 0.0,
    next_due_date: str | None = None,
    documind_client: DocuMindClient | None = None,
    contacts_client: GoogleContactsClient | None = None,
    whatsapp_client: WhatsAppClient | None = None,
) -> tuple[str, str, str]:
    if is_historical_student(student_row.get("ia_number")):
        return "Not Applicable (Historical)", "skipped_historical_student", "skipped_historical_student"

    settings = get_settings()
    gc = contacts_client or GoogleContactsClient()
    wa = whatsapp_client or WhatsAppClient()
    class_grade = str(student_row.get("class_grade") or "10").strip()
    board = str(student_row.get("board") or "CBSE").strip()

    contact_name = format_google_contact_name(
        student_row["student_name"],
        board=board,
        class_grade=class_grade,
        subjects=subjects,
        academic_year_from=year_from,
        academic_year_to=year_to,
        batch=batch,
    )
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT sync_status FROM google_contacts_sync
                WHERE RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10)
                    = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                  AND sync_status ILIKE 'Saved%%'
                LIMIT 1
                """,
                (student_row["parent_phone"],),
            )
            already_saved_contact = cur.fetchone() is not None

    if not is_first_payment:
        contact_status = "Skipped (Already Synced)" if already_saved_contact else "Skipped (Subsequent Payment)"
    elif already_saved_contact:
        contact_status = "Skipped (Already Synced)"
    elif (not settings.geniecampus_payment_test_only) and (not settings.google_contacts_production_enabled) and (contacts_client is None):
        contact_status = "Held (Stage 3 Pending)"
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                    VALUES (%s, %s, NULL, 'Held (Stage 3 Pending)', NOW())
                    ON CONFLICT (phone) DO NOTHING
                    """,
                    (student_row["parent_phone"], contact_name),
                )
    else:
        try:
            c_res = await gc.sync_contact(
                name=contact_name,
                raw_phone=student_row["parent_phone"],
            )
            contact_status = str(c_res.get("status") or "Saved")
        except Exception as c_exc:
            contact_status = f"Failed: {str(c_exc)[:120]}"
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                        VALUES (%s, %s, NULL, 'Failed', NOW())
                        ON CONFLICT (phone) DO UPDATE
                            SET contact_name = EXCLUDED.contact_name,
                                sync_status = 'Failed',
                                synced_at = NOW()
                        """,
                        (student_row["parent_phone"], contact_name),
                    )
                    cur.execute(
                        """
                        INSERT INTO automation_logs (workflow_name, ia_number, status, error_message)
                        VALUES ('google_contacts_sync', %s, 'error', %s)
                        """,
                        (student_row["ia_number"], str(c_exc)[:300]),
                    )

    wa_pdf_status = "skipped_no_document"
    if event_ref and (doc_id or receipt_no):
        wa_pdf_status = await _deliver_whatsapp_payment_acknowledgement(
            student_row=student_row,
            doc_id=doc_id,
            receipt_no=receipt_no,
            event_ref=event_ref,
            payment_amount=payment_amount,
            balance_fee=balance_fee,
            next_due_date=next_due_date,
            documind_client=documind_client,
            whatsapp_client=wa,
        )

    wa_status = "skipped_subsequent_payment"
    if is_first_payment:
        contact_ok = not contact_status.startswith(("Failed", "Held", "Not Applicable"))
        if not contact_ok:
            wa_status = "held_contact_pending"
        else:
            from services.group_directory_service import find_matching_group, resolve_batch_label, subject_candidates

            subj_code, _ = subject_candidates(subjects)
            canonical_board = normalize_board_name(board) or board
            resolved_batch = resolve_batch_label(
                batch=batch,
                academic_year_from=year_from,
                academic_year_to=year_to,
                academic_year=student_row.get("academic_year"),
            )
            group_key = f"{canonical_board}|{class_grade}|{subj_code}|{resolved_batch}".lower()
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT status FROM whatsapp_group_invite_log WHERE ia_number = %s AND group_key = %s",
                        (student_row["ia_number"], group_key),
                    )
                    existing_inv = cur.fetchone()
                    already_invited = bool(
                        existing_inv and existing_inv["status"] in ("sent", "mock_sent", "api_accepted")
                    )
                    grp_row = find_matching_group(
                        cur,
                        board=board,
                        class_grade=class_grade,
                        subjects=subjects,
                        batch=resolved_batch,
                    )
            auth = resolve_whatsapp_authorization(
                ia_number=student_row.get("ia_number"),
                parent_phone=student_row.get("parent_phone"),
                student_consent=student_row.get("whatsapp_consent"),
            )
            effective_consent = auth["eligible"]

            if already_invited:
                wa_status = "skipped_already_invited"
            elif not grp_row or not grp_row.get("group_invite_link"):
                wa_status = "pending_group_configuration"
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO whatsapp_group_invite_log (ia_number, group_key, status, reason, wamid, sent_at)
                            VALUES (%s, %s, 'pending_group_configuration', 'No active real group link configured yet', NULL, NOW())
                            ON CONFLICT (ia_number, group_key) DO UPDATE
                                SET status = EXCLUDED.status,
                                    reason = EXCLUDED.reason,
                                    sent_at = NOW()
                                WHERE whatsapp_group_invite_log.status NOT IN ('sent', 'mock_sent', 'api_accepted')
                            """,
                            (student_row["ia_number"], group_key),
                        )
            else:
                wa_resp = await wa.send_template_message(
                    to_phone=student_row["parent_phone"],
                    template_name="class_group_invitation",
                    body_params=[
                        student_row["parent_name"],
                        f"Class {class_grade} - {canonical_board}",
                        student_row["student_name"],
                        student_row["ia_number"],
                        grp_row["group_invite_link"],
                    ],
                    consent_granted=effective_consent,
                    ia_number=student_row["ia_number"],
                    idempotency_key=f"wa-grp:{student_row['ia_number']}:{group_key}",
                    authorization_source=auth["source"],
                    authorization_reason=auth["reason"],
                )
                wa_status = str(wa_resp.get("status") or "skipped")
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO whatsapp_group_invite_log (ia_number, group_key, status, reason, wamid, sent_at)
                            VALUES (%s, %s, %s, %s, %s, NOW())
                            ON CONFLICT (ia_number, group_key) DO UPDATE
                                SET status = EXCLUDED.status,
                                    reason = EXCLUDED.reason,
                                    wamid = COALESCE(EXCLUDED.wamid, whatsapp_group_invite_log.wamid),
                                    sent_at = NOW()
                                WHERE whatsapp_group_invite_log.status NOT IN ('sent', 'mock_sent', 'api_accepted')
                            """,
                            (
                                student_row["ia_number"],
                                group_key,
                                wa_status,
                                None if wa_status in ("sent", "mock_sent", "api_accepted") else wa_status,
                                wa_resp.get("message_id"),
                            ),
                        )
    return contact_status, wa_pdf_status, wa_status


async def _complete_post_receipt_onboarding(
    *,
    student_row: dict[str, Any],
    subjects: list[str] | Any,
    year_from: str | None,
    year_to: str | None,
    batch: str | None,
    is_first_payment: bool,
    contacts_client: GoogleContactsClient | None = None,
    whatsapp_client: WhatsAppClient | None = None,
) -> tuple[str, str]:
    contact_status, _wa_pdf, wa_status = await _complete_post_receipt_onboarding_with_pdf(
        student_row=student_row,
        subjects=subjects,
        year_from=year_from,
        year_to=year_to,
        batch=batch,
        is_first_payment=is_first_payment,
        contacts_client=contacts_client,
        whatsapp_client=whatsapp_client,
    )
    return contact_status, wa_status


async def resume_post_receipt_onboarding(
    transaction_ref: str | None = None,
    doc_id: str | None = None,
    receipt_no: str | None = None,
    *,
    ia_number: str | None = None,
    is_first_payment: bool | None = None,
    documind_client: DocuMindClient | None = None,
    contacts_client: GoogleContactsClient | None = None,
    whatsapp_client: WhatsAppClient | None = None,
) -> dict[str, Any]:
    """
    Automatically resume Google Contact saving, WhatsApp payment acknowledgement PDF delivery,
    and one-time class group invitation after a failed or Stage-1-held receipt is recovered
    in billing_queue. Uses current payments + students tables (no legacy payment_first_sync_seen).
    """
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            pay_row = None
            if transaction_ref:
                cur.execute(
                    """
                    SELECT ia_number, transaction_ref, amount, installment_no,
                           documind_document_id, documind_receipt_no
                    FROM payments
                    WHERE transaction_ref = %s
                    LIMIT 1
                    """,
                    (transaction_ref,),
                )
                pay_row = cur.fetchone()
            if pay_row is None and ia_number:
                cur.execute(
                    """
                    SELECT ia_number, transaction_ref, amount, installment_no,
                           documind_document_id, documind_receipt_no
                    FROM payments
                    WHERE ia_number = %s
                    ORDER BY installment_no DESC
                    LIMIT 1
                    """,
                    (ia_number,),
                )
                pay_row = cur.fetchone()
            resolved_ia = (pay_row["ia_number"] if pay_row else None) or ia_number
            if not resolved_ia:
                return {"status": "payment_not_found"}
            if is_historical_student(resolved_ia):
                return {"status": "blocked_historical_student"}
            cur.execute("SELECT * FROM students WHERE ia_number = %s LIMIT 1", (resolved_ia,))
            student_row = cur.fetchone()

    if not student_row:
        return {"status": "student_not_found"}
    if student_row.get("is_archived"):
        return {"status": "skipped_student_archived"}

    resolved_doc_id = doc_id or (pay_row.get("documind_document_id") if pay_row else None) or student_row.get("documind_document_id")
    resolved_receipt = receipt_no or (pay_row.get("documind_receipt_no") if pay_row else None) or student_row.get("documind_receipt_no")
    if not (resolved_doc_id or resolved_receipt):
        return {"status": "held_acknowledgement_pending"}

    resolved_tx_ref = transaction_ref or (pay_row["transaction_ref"] if pay_row else None)
    resolved_amt = float(pay_row["amount"]) if pay_row and pay_row.get("amount") is not None else float(student_row.get("paid_amount") or 0)
    resolved_first = (
        bool(is_first_payment)
        if is_first_payment is not None
        else (int(pay_row.get("installment_no") or 1) == 1 if pay_row else True)
    )
    balance_val = float(
        student_row["balance_fee"]
        if student_row.get("balance_fee") is not None
        else max(float(student_row.get("agreed_fee") or 0) - float(student_row.get("paid_amount") or 0), 0.0)
    )
    due_str = (
        student_row["next_due_date"].isoformat()
        if hasattr(student_row.get("next_due_date"), "isoformat")
        else (str(student_row["next_due_date"]) if student_row.get("next_due_date") else None)
    )

    contact_status, wa_pdf_status, wa_status = await _complete_post_receipt_onboarding_with_pdf(
        student_row=dict(student_row),
        subjects=student_row.get("subjects") or [],
        year_from=None,
        year_to=None,
        batch=student_row.get("academic_year"),
        is_first_payment=resolved_first,
        doc_id=str(resolved_doc_id) if resolved_doc_id else None,
        receipt_no=str(resolved_receipt) if resolved_receipt else None,
        event_ref=str(resolved_tx_ref) if resolved_tx_ref else None,
        payment_amount=resolved_amt,
        balance_fee=balance_val,
        next_due_date=due_str,
        documind_client=documind_client,
        contacts_client=contacts_client,
        whatsapp_client=whatsapp_client,
    )
    return {
        "status": "resumed",
        "ia_number": resolved_ia,
        "contact_sync_status": contact_status,
        "whatsapp_pdf_status": wa_pdf_status,
        "whatsapp_invite_status": wa_status,
    }


MAX_WHATSAPP_RETRIES = 5


async def reconcile_and_retry_whatsapp_outbox(
    *,
    documind_client: DocuMindClient | None = None,
    whatsapp_client: WhatsAppClient | None = None,
) -> dict[str, Any]:
    """
    1. Reconcile uncertain WhatsApp outcomes ('needs_reconciliation') against Meta webhook
       events BEFORE retrying — never blindly re-send an unconfirmed timeout.
    2. When outbound WhatsApp sending is enabled (or in mock mode), automatically retry:
       - transient 'failed' outbox rows (bounded retry_count < 5 with exponential backoff)
       - 'skipped_send_disabled' rows held during staged activation before WHATSAPP_SEND_ENABLED=true.
    Strictly preserves historical student exclusion, verified consent, and one-time group invite rules.
    """
    settings = get_settings()
    dm = documind_client or DocuMindClient()
    wa = whatsapp_client or WhatsAppClient()

    reconciled_count = 0
    still_uncertain = 0
    retried_results: list[dict[str, Any]] = []

    # Phase 1: Reconcile uncertain timeout rows against persisted Meta webhook events
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, wamid, ia_number, template_name
                FROM whatsapp_outbox
                WHERE status = 'needs_reconciliation'
                  AND COALESCE(provider, 'meta_cloud') = 'meta_cloud'
                ORDER BY updated_at ASC
                LIMIT 25
                """
            )
            uncertain_rows = cur.fetchall()
            for urow in uncertain_rows:
                wamid = urow.get("wamid")
                if wamid:
                    cur.execute(
                        """
                        SELECT status FROM whatsapp_webhook_events
                        WHERE wamid = %s AND status IN ('sent', 'delivered', 'read', 'failed')
                        ORDER BY CASE status WHEN 'read' THEN 4 WHEN 'delivered' THEN 3 WHEN 'sent' THEN 2 ELSE 1 END DESC,
                                 received_at DESC
                        LIMIT 1
                        """,
                        (wamid,),
                    )
                    ev = cur.fetchone()
                    if ev:
                        mapped = {"sent": "api_accepted", "delivered": "delivered", "read": "read", "failed": "failed"}.get(ev["status"], ev["status"])
                        cur.execute(
                            "UPDATE whatsapp_outbox SET status = %s, last_error = NULL, next_retry_at = NULL, updated_at = NOW() WHERE id = %s",
                            (mapped, urow["id"]),
                        )
                        reconciled_count += 1
                        continue
                still_uncertain += 1

    # Phase 2: Retry transient failed rows & Stage-4-held 'skipped_send_disabled' rows ONLY when enabled
    if not (settings.whatsapp_send_enabled or settings.whatsapp_mode == "mock"):
        return {
            "reconciled": reconciled_count,
            "still_needs_reconciliation": still_uncertain,
            "retried": 0,
            "results": [],
        }

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT wo.id, wo.idempotency_key, wo.ia_number, wo.template_name, wo.body_params,
                       wo.document_id, wo.status, wo.retry_count,
                       s.parent_phone, s.whatsapp_consent, s.student_name, s.parent_name,
                       s.agreed_fee, s.paid_amount, s.balance_fee, s.documind_receipt_no
                FROM whatsapp_outbox wo
                JOIN students s ON s.ia_number = wo.ia_number
                WHERE COALESCE(wo.provider, 'meta_cloud') = 'meta_cloud'
                  AND COALESCE(s.is_archived, FALSE) = FALSE
                  AND COALESCE(s.is_historical, FALSE) = FALSE
                  AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = wo.ia_number)
                  AND (
                      wo.status = 'skipped_send_disabled'
                      OR (
                          wo.status = 'failed'
                          AND wo.retry_count < %s
                          AND (wo.next_retry_at IS NULL OR wo.next_retry_at <= NOW())
                      )
                      OR (
                          wo.status = 'skipped_no_authoritative_consent'
                          AND s.demo_run_id IS NULL
                          AND NOT EXISTS (
                              SELECT 1 FROM whatsapp_consent_records wcr_opt
                              WHERE RIGHT(REGEXP_REPLACE(wcr_opt.phone, '[^0-9]', '', 'g'), 10)
                                  = RIGHT(REGEXP_REPLACE(s.parent_phone, '[^0-9]', '', 'g'), 10)
                                AND COALESCE(wcr_opt.opt_out, FALSE) = TRUE
                          )
                          AND (
                              COALESCE(s.whatsapp_consent, FALSE) = TRUE
                              OR EXISTS (
                                  SELECT 1 FROM whatsapp_consent_records wcr
                                  WHERE RIGHT(REGEXP_REPLACE(wcr.phone, '[^0-9]', '', 'g'), 10)
                                      = RIGHT(REGEXP_REPLACE(s.parent_phone, '[^0-9]', '', 'g'), 10)
                                    AND wcr.consent_granted = TRUE
                                    AND COALESCE(wcr.opt_out, FALSE) = FALSE
                              )
                              OR EXISTS (
                                  SELECT 1 FROM whatsapp_consent_policy p
                                  WHERE p.id = 1
                                    AND p.in_person_policy_enabled = TRUE
                                    AND p.approved_by IS NOT NULL
                              )
                          )
                      )
                  )
                ORDER BY wo.created_at ASC
                LIMIT 20
                """,
                (MAX_WHATSAPP_RETRIES,),
            )
            due_rows = cur.fetchall()

    for row in due_rows:
        ia_num = row["ia_number"]
        if is_historical_student(ia_num):
            continue
        if is_student_archived(ia_num):
            continue
        auth = resolve_whatsapp_authorization(
            ia_number=ia_num,
            parent_phone=row["parent_phone"],
            student_consent=row.get("whatsapp_consent"),
        )
        effective_consent = auth["eligible"]
        if not effective_consent:
            if auth["opt_out"]:
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            UPDATE whatsapp_outbox
                            SET status = 'skipped_opted_out',
                                authorization_source = %s,
                                authorization_reason = %s,
                                last_error = %s,
                                next_retry_at = NULL,
                                updated_at = NOW()
                            WHERE id = %s
                            """,
                            (auth["source"], auth["reason"], auth["reason"][:400], row["id"]),
                        )
            continue

        if auth["source"] == "admission_policy_in_person_sop":
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE students
                        SET whatsapp_consent = TRUE,
                            whatsapp_auth_source = %s,
                            whatsapp_auth_reason = %s,
                            updated_at = NOW()
                        WHERE ia_number = %s
                          AND (COALESCE(whatsapp_consent, FALSE) = FALSE OR whatsapp_auth_source IS DISTINCT FROM %s)
                        """,
                        (auth["source"], auth["reason"], ia_num, auth["source"]),
                    )

        tpl_name = str(row["template_name"])
        idem_key = str(row["idempotency_key"])
        raw_params = row.get("body_params") or []
        body_params = list(raw_params) if isinstance(raw_params, list) else []

        # Guard one-time class_group_invitation against duplicates via whatsapp_group_invite_log
        group_key = None
        if tpl_name == "class_group_invitation":
            if idem_key.startswith(f"wa-grp:{ia_num}:"):
                group_key = idem_key[len(f"wa-grp:{ia_num}:"):]
            if group_key:
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "SELECT 1 FROM whatsapp_group_invite_log WHERE ia_number = %s AND group_key = %s AND status IN ('sent', 'mock_sent', 'api_accepted')",
                            (ia_num, group_key),
                        )
                        if cur.fetchone():
                            cur.execute(
                                "UPDATE whatsapp_outbox SET status = 'duplicate_prevented', next_retry_at = NULL, updated_at = NOW() WHERE id = %s",
                                (row["id"],),
                            )
                            retried_results.append({"outbox_id": str(row["id"]), "ia_number": ia_num, "template_name": tpl_name, "status": "duplicate_prevented"})
                            continue

        pdf_bytes = None
        doc_filename = None
        if tpl_name == "payment_acknowledgement":
            ack_ref = (body_params[1] if len(body_params) > 1 else None) or row.get("documind_receipt_no") or idem_key
            doc_filename = f"{ack_ref}.pdf"
            try:
                pdf_bytes = await dm.download_document_pdf(
                    str(row.get("document_id") or ack_ref),
                    fallback_student={
                        "receipt_no": ack_ref,
                        "ia_number": ia_num,
                        "student_name": row["student_name"],
                        "parent_name": row["parent_name"],
                        "agreed_fee": float(row.get("agreed_fee") or 0),
                        "amount_paid": float(row.get("paid_amount") or 0),
                        "balance_fee": float(row.get("balance_fee") or 0),
                        "payment_date": _format_observed_detection_ist(),
                    },
                )
            except Exception as pdf_exc:
                next_cnt = int(row.get("retry_count") or 0) + 1
                new_st = "failed_permanent" if next_cnt >= MAX_WHATSAPP_RETRIES else "failed"
                backoff = None if new_st == "failed_permanent" else datetime.now(timezone.utc) + timedelta(minutes=min(60, 5 * (2 ** max(0, next_cnt - 1))))
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "UPDATE whatsapp_outbox SET status = %s, retry_count = %s, last_error = %s, next_retry_at = %s, updated_at = NOW() WHERE id = %s",
                            (new_st, next_cnt, f"PDF download retry failed: {str(pdf_exc)[:300]}", backoff, row["id"]),
                        )
                retried_results.append({"outbox_id": str(row["id"]), "ia_number": ia_num, "status": new_st})
                continue

        wa_resp = await wa.send_template_message(
            to_phone=row["parent_phone"],
            template_name=tpl_name,
            body_params=body_params,
            consent_granted=effective_consent,
            document_bytes=pdf_bytes,
            document_filename=doc_filename,
            document_id=str(row["document_id"]) if row.get("document_id") else None,
            ia_number=ia_num,
            idempotency_key=idem_key,
            authorization_source=auth["source"],
            authorization_reason=auth["reason"],
        )
        res_status = str(wa_resp.get("status") or "failed")
        if res_status == "failed":
            next_cnt = int(row.get("retry_count") or 0) + 1
            if next_cnt >= MAX_WHATSAPP_RETRIES:
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "UPDATE whatsapp_outbox SET status = 'failed_permanent', next_retry_at = NULL, updated_at = NOW() WHERE id = %s",
                            (row["id"],),
                        )
                res_status = "failed_permanent"
            else:
                backoff = datetime.now(timezone.utc) + timedelta(minutes=min(60, 5 * (2 ** max(0, next_cnt - 1))))
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "UPDATE whatsapp_outbox SET next_retry_at = %s, updated_at = NOW() WHERE id = %s",
                            (backoff, row["id"]),
                        )
        elif tpl_name == "class_group_invitation" and group_key and res_status in ("sent", "mock_sent", "api_accepted"):
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO whatsapp_group_invite_log (ia_number, group_key, status, reason, wamid, sent_at)
                        VALUES (%s, %s, %s, NULL, %s, NOW())
                        ON CONFLICT (ia_number, group_key) DO UPDATE
                            SET status = EXCLUDED.status,
                                reason = NULL,
                                wamid = COALESCE(EXCLUDED.wamid, whatsapp_group_invite_log.wamid),
                                sent_at = NOW()
                            WHERE whatsapp_group_invite_log.status NOT IN ('sent', 'mock_sent', 'api_accepted')
                        """,
                        (ia_num, group_key, res_status, wa_resp.get("message_id")),
                    )

        retried_results.append({
            "outbox_id": str(row["id"]),
            "ia_number": ia_num,
            "template_name": tpl_name,
            "status": res_status,
            "message_id": wa_resp.get("message_id"),
        })

    return {
        "reconciled": reconciled_count,
        "still_needs_reconciliation": still_uncertain,
        "retried": len(retried_results),
        "results": retried_results,
    }


async def dispatch_pending_whatsapp_after_consent(
    ia_number: str,
    *,
    documind_client: DocuMindClient | None = None,
    contacts_client: GoogleContactsClient | None = None,
    whatsapp_client: WhatsAppClient | None = None,
) -> dict[str, Any]:
    """
    When authoritative parent WhatsApp consent is recorded for an eligible post-cutover student,
    automatically dispatch any previously held (skipped_no_authoritative_consent) payment
    acknowledgement PDF and one-time class group invitation (after verified contact sync).
    Historical students are strictly blocked.
    """
    if is_historical_student(ia_number):
        return {"status": "blocked_historical_student", "pdf_status": "skipped_historical_student", "invite_status": "skipped_historical_student"}
    if is_student_archived(ia_number):
        return {"status": "skipped_student_archived", "pdf_status": "skipped_student_archived", "invite_status": "skipped_student_archived"}

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM students WHERE ia_number = %s LIMIT 1", (ia_number,))
            student_row = cur.fetchone()
            if not student_row:
                return {"status": "student_not_found"}
            cur.execute(
                """
                SELECT transaction_ref, amount, documind_document_id, documind_receipt_no, installment_no
                FROM payments
                WHERE ia_number = %s
                  AND (documind_document_id IS NOT NULL OR documind_receipt_no IS NOT NULL)
                ORDER BY installment_no ASC, created_at ASC
                """,
                (ia_number,),
            )
            doc_payments = cur.fetchall()

    if not doc_payments:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM payments WHERE ia_number = %s LIMIT 1", (ia_number,))
                has_any_pay = cur.fetchone() is not None
        if not has_any_pay:
            return {"status": "no_confirmed_payment_yet"}
        return {"status": "held_acknowledgement_pending"}

    auth = resolve_whatsapp_authorization(
        ia_number=ia_number,
        parent_phone=student_row["parent_phone"],
        student_consent=student_row.get("whatsapp_consent"),
    )
    effective_consent = auth["eligible"]
    if not effective_consent:
        return {"status": "skipped_opted_out" if auth["opt_out"] else "skipped_no_authoritative_consent", "authorization_source": auth["source"], "authorization_reason": auth["reason"]}

    due_str = (
        student_row["next_due_date"].isoformat()
        if hasattr(student_row.get("next_due_date"), "isoformat")
        else (str(student_row["next_due_date"]) if student_row.get("next_due_date") else None)
    )
    agreed_total = float(student_row.get("agreed_fee") or 0)
    running_paid = 0.0
    earlier_statuses: list[dict[str, Any]] = []
    for pay_item in doc_payments[:-1]:
        p_amt = float(pay_item["amount"])
        running_paid += p_amt
        p_doc_id = pay_item.get("documind_document_id") or student_row.get("documind_document_id")
        p_rec_no = pay_item.get("documind_receipt_no") or student_row.get("documind_receipt_no")
        p_ref = str(pay_item["transaction_ref"])
        p_bal = max(agreed_total - running_paid, 0.0)
        st = await _deliver_whatsapp_payment_acknowledgement(
            student_row=dict(student_row),
            doc_id=str(p_doc_id) if p_doc_id else None,
            receipt_no=str(p_rec_no) if p_rec_no else None,
            event_ref=p_ref,
            payment_amount=p_amt,
            balance_fee=p_bal,
            next_due_date=due_str,
            documind_client=documind_client,
            whatsapp_client=whatsapp_client,
        )
        earlier_statuses.append({"transaction_ref": p_ref, "status": st})

    latest_pay = doc_payments[-1]
    doc_id = latest_pay.get("documind_document_id") or student_row.get("documind_document_id")
    receipt_no = latest_pay.get("documind_receipt_no") or student_row.get("documind_receipt_no")
    event_ref = str(latest_pay["transaction_ref"])
    balance_val = float(
        student_row["balance_fee"]
        if student_row.get("balance_fee") is not None
        else max(agreed_total - float(student_row.get("paid_amount") or 0), 0.0)
    )
    contact_status, wa_pdf_status, wa_invite_status = await _complete_post_receipt_onboarding_with_pdf(
        student_row=dict(student_row),
        subjects=student_row.get("subjects") or [],
        year_from=None,
        year_to=None,
        batch=student_row.get("academic_year"),
        is_first_payment=True,
        doc_id=str(doc_id) if doc_id else None,
        receipt_no=str(receipt_no) if receipt_no else None,
        event_ref=event_ref,
        payment_amount=float(latest_pay["amount"]),
        balance_fee=balance_val,
        next_due_date=due_str,
        documind_client=documind_client,
        contacts_client=contacts_client,
        whatsapp_client=whatsapp_client,
    )
    return {
        "status": "dispatched",
        "contact_sync_status": contact_status,
        "whatsapp_pdf_status": wa_pdf_status,
        "whatsapp_invite_status": wa_invite_status,
        "earlier_installments": earlier_statuses,
    }


async def process_pending_group_invitations(
    *,
    contacts_client: GoogleContactsClient | None = None,
    whatsapp_client: WhatsAppClient | None = None,
) -> dict[str, Any]:
    """
    Automatically process durable pending group invitations (e.g., after staff configure
    a real group link or grant consent / enable sending), rechecking:
    - Non-historical post-cutover student eligibility + confirmed payment
    - Verified Google Contact synchronization
    - Authoritative WhatsApp consent (respecting opt-out)
    - Matching active group directory entry (board, class, subject, batch)
    - One-time invite duplicate prevention
    """
    from services.group_directory_service import find_matching_group, resolve_batch_label, subject_candidates

    settings = get_settings()
    wa = whatsapp_client or WhatsAppClient()

    if not (settings.whatsapp_send_enabled or settings.whatsapp_mode == "mock" or whatsapp_client is not None):
        return {"processed": 0, "sent": 0, "results": [], "detail": "whatsapp_send_disabled"}

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT ON (s.ia_number)
                       inv.id AS invite_id, inv.group_key, inv.status AS current_status,
                       s.*
                FROM whatsapp_group_invite_log inv
                JOIN students s ON s.ia_number = inv.ia_number
                WHERE inv.status NOT IN ('sent', 'mock_sent', 'api_accepted', 'cancelled_student_removed')
                  AND s.demo_run_id IS NULL
                  AND COALESCE(s.is_archived, FALSE) = FALSE
                  AND COALESCE(s.is_historical, FALSE) = FALSE
                  AND COALESCE(s.paid_amount, 0) > 0
                  AND s.documind_receipt_no IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)
                ORDER BY s.ia_number, inv.sent_at ASC
                LIMIT 25
                """
            )
            pending_rows = cur.fetchall()

    results: list[dict[str, Any]] = []
    sent_count = 0
    for row in pending_rows:
        ia_num = row["ia_number"]
        if is_historical_student(ia_num):
            continue
        if row.get("is_archived") or is_student_archived(ia_num):
            continue

        # Verify Google Contact synchronization first
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT sync_status FROM google_contacts_sync
                    WHERE RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10)
                        = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                      AND (sync_status ILIKE 'Saved%%' OR sync_status ILIKE 'Already Exists%%')
                    LIMIT 1
                    """,
                    (row["parent_phone"],),
                )
                contact_verified = cur.fetchone() is not None
        if not contact_verified:
            results.append({"ia_number": ia_num, "status": "held_contact_pending"})
            continue

        auth = resolve_whatsapp_authorization(
            ia_number=ia_num,
            parent_phone=row["parent_phone"],
            student_consent=row.get("whatsapp_consent"),
        )
        effective_consent = auth["eligible"]
        if not effective_consent:
            results.append({"ia_number": ia_num, "status": "skipped_opted_out" if auth["opt_out"] else "skipped_no_authoritative_consent", "reason": auth["reason"]})
            continue

        board = str(row.get("board") or "CBSE").strip()
        class_grade = str(row.get("class_grade") or "10").strip()
        subjects = row.get("subjects") or []
        resolved_batch = resolve_batch_label(batch=row.get("academic_year"), academic_year=row.get("academic_year"))
        subj_code, _ = subject_candidates(subjects)
        canonical_board = normalize_board_name(board) or board
        canonical_group_key = f"{canonical_board}|{class_grade}|{subj_code}|{resolved_batch}".lower()

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM whatsapp_group_invite_log WHERE ia_number = %s AND group_key = %s AND status IN ('sent', 'mock_sent', 'api_accepted') LIMIT 1",
                    (ia_num, canonical_group_key),
                )
                if cur.fetchone():
                    results.append({"ia_number": ia_num, "status": "skipped_already_invited"})
                    continue
                grp_row = find_matching_group(
                    cur,
                    board=board,
                    class_grade=class_grade,
                    subjects=subjects,
                    batch=resolved_batch,
                )

        if not grp_row or not grp_row.get("group_invite_link"):
            results.append({"ia_number": ia_num, "status": "pending_group_configuration"})
            continue

        wa_resp = await wa.send_template_message(
            to_phone=row["parent_phone"],
            template_name="class_group_invitation",
            body_params=[
                row["parent_name"],
                f"Class {class_grade} - {canonical_board}",
                row["student_name"],
                ia_num,
                grp_row["group_invite_link"],
            ],
            consent_granted=effective_consent,
            ia_number=ia_num,
            idempotency_key=f"wa-grp:{ia_num}:{canonical_group_key}",
            authorization_source=auth["source"],
            authorization_reason=auth["reason"],
        )
        wa_status = str(wa_resp.get("status") or "skipped")
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE whatsapp_group_invite_log
                    SET group_key = %s,
                        status = %s,
                        reason = %s,
                        wamid = COALESCE(%s, wamid),
                        sent_at = NOW()
                    WHERE id = %s AND status NOT IN ('sent', 'mock_sent', 'api_accepted')
                    """,
                    (
                        canonical_group_key,
                        wa_status,
                        None if wa_status in ("sent", "mock_sent", "api_accepted") else wa_status,
                        wa_resp.get("message_id"),
                        row["invite_id"],
                    ),
                )
        if wa_status in ("sent", "mock_sent", "api_accepted"):
            sent_count += 1
        results.append({"ia_number": ia_num, "group_key": canonical_group_key, "status": wa_status})

    return {"processed": len(results), "sent": sent_count, "results": results}


async def payment_first_sync_loop() -> None:
    settings = get_settings()
    interval = max(15, int(settings.geniecampus_payment_sync_interval_seconds or 60))
    while True:
        try:
            if get_settings().geniecampus_payment_sync_enabled:
                await sync_confirmed_payments()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Unhandled error in payment_first_sync_loop: %s", exc)
        await asyncio.sleep(interval)
