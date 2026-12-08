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
import logging
from datetime import datetime, timezone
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
    Capture a durable read-only baseline of all existing Railway students and their current
    fee_paid amounts so no historical student ever triggers automatic Google Contact creation,
    WhatsApp group invitations, or pre-activation document generation.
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
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            for r_no, f_id, f_paid, f_tot in rows:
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
                if f_id is not None and float(f_paid or 0) > 0:
                    cur.execute(
                        """
                        INSERT INTO payment_first_fee_seen (
                            remote_fee_id, roll_no, fee_paid, previous_fee_paid, total_fee,
                            last_delta, receipt_verification_status, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, 0, 'Historical Baseline (Protected)', NOW())
                        ON CONFLICT (remote_fee_id) DO NOTHING
                        """,
                        (int(f_id), str(r_no), int(f_paid or 0), int(f_paid or 0), int(f_tot or 0)),
                    )
            cur.execute("SELECT COUNT(*) AS cnt FROM historical_student_baseline")
            total_hist = int(cur.fetchone()["cnt"])
            cur.execute(
                """
                UPDATE payment_first_sync_state
                SET historical_baseline_captured = TRUE,
                    historical_baseline_count = %s,
                    production_activation_at = COALESCE(production_activation_at, NOW())
                WHERE id = 1
                """,
                (total_hist,),
            )
    return {
        "status": "baseline_captured",
        "newly_captured": inserted,
        "total_historical_students": total_hist,
    }


def sync_historical_paid_students_to_dashboard(conn_factory: Callable[[], Any] | None = None) -> dict[str, Any]:
    """
    Ensure all paid historical students (fees.fee_paid > 0) are visible in the local
    dashboard with accurate student details, agreed fee, paid amount, pending balance,
    and next_due_date, WITHOUT triggering DocuMind, Google Contacts, or WhatsApp.
    """
    factory = conn_factory or _open_railway_readonly_conn
    with factory() as rconn:
        with rconn.cursor() as rcur:
            rcur.execute(
                """
                SELECT s.roll_no, f.id AS fee_id, COALESCE(f.total_fee, 0) AS total_fee,
                       COALESCE(f.fee_paid, 0) AS fee_paid, f.next_due,
                       s.name, s.class, s.board, s.phone, s.parent_name, s.secondary_contact,
                       s.batch, s.academic_year_from, s.academic_year_to
                FROM public.students s
                JOIN public.fees f ON f.roll_no = s.roll_no
                WHERE f.fee_paid > 0
                ORDER BY f.id ASC
                """
            )
            paid_rows = rcur.fetchall()

            subjects_by_roll: dict[str, list[str]] = {}
            for row in paid_rows:
                r_no = row[0]
                if r_no not in subjects_by_roll:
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
                    subjects_by_roll[r_no] = [x[0] for x in rcur.fetchall() if x and x[0]]

    synced = 0
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            for row in paid_rows:
                (
                    r_no, f_id, f_total, f_paid, f_due,
                    s_name, s_cls, s_brd, s_phone, s_pname, s_sec,
                    batch, y_from, y_to,
                ) = row
                raw_p = s_phone or s_sec or "9000000000"
                try:
                    parent_phone = normalize_indian_phone(raw_p)
                except ValueError:
                    parent_phone = "+919000000000"
                student_phone = _safe_optional_phone(s_sec)
                if student_phone == parent_phone:
                    student_phone = None

                agreed = max(float(f_total or f_paid), 0.0)
                paid = max(float(f_paid or 0.0), 0.0)
                balance = max(agreed - paid, 0.0)
                pay_status = "Paid" if balance <= 0 else "Partial"
                due_val = f_due.isoformat() if hasattr(f_due, "isoformat") else (str(f_due) if f_due else None)
                if balance <= 0:
                    due_val = None
                acad_year = str(batch or (f"{y_from}-{y_to}" if y_from and y_to else "")).strip() or None
                subjs = subjects_by_roll.get(r_no, [])

                cur.execute("SELECT id, documind_receipt_no, onboarding_status FROM students WHERE ia_number = %s LIMIT 1", (r_no,))
                existing = cur.fetchone()
                if existing:
                    cur.execute(
                        """
                        UPDATE students
                        SET agreed_fee = %s,
                            paid_amount = %s,
                            payment_status = %s,
                            next_due_date = %s,
                            subjects = CASE WHEN %s <> '{}' THEN %s ELSE subjects END,
                            academic_year = COALESCE(%s, academic_year),
                            is_historical = TRUE,
                            historical_classified_at = COALESCE(historical_classified_at, NOW()),
                            updated_at = NOW()
                        WHERE ia_number = %s
                        """,
                        (agreed, paid, pay_status, due_val, subjs, subjs, acad_year, r_no),
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO students (
                            ia_number, student_name, parent_name, class_grade, board, subjects,
                            academic_year, parent_phone, student_phone, whatsapp_consent,
                            gross_fee, discount_amount, agreed_fee, paid_amount, total_terms,
                            next_due_date, admission_status, payment_status, onboarding_status,
                            idempotency_key, is_historical, historical_classified_at
                        )
                        VALUES (
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, FALSE,
                            %s, 0, %s, %s, 3,
                            %s, 'Converted', %s, 'Completed',
                            %s, TRUE, NOW()
                        )
                        ON CONFLICT (ia_number) DO NOTHING
                        """,
                        (
                            r_no,
                            (s_name or "Student").strip(),
                            (s_pname or "Parent").strip(),
                            str(s_cls or "10").strip(),
                            str(s_brd or "CBSE").strip(),
                            subjs,
                            acad_year,
                            parent_phone,
                            student_phone,
                            agreed,
                            agreed,
                            paid,
                            due_val,
                            pay_status,
                            f"GC-HIST-{f_id}",
                        ),
                    )
                synced += 1
    return {"status": "ok", "paid_historical_students_synced": synced}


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

    baseline_max = int(state.get("baseline_max_payment_id") or 0)
    last_pid = int(state.get("last_synced_payment_id") or 0)
    query_after_id = max(baseline_max, last_pid - 20)

    baseline_fee_max = int(state.get("baseline_max_fee_id") or 191)
    last_fee_id = int(state.get("last_synced_fee_id") or baseline_fee_max)
    query_after_fee_id = max(baseline_fee_max, last_fee_id - 20)

    factory = conn_factory or _open_railway_readonly_conn
    dm = documind_client or DocuMindClient()
    gc = contacts_client or GoogleContactsClient()
    wa = whatsapp_client or WhatsAppClient()

    # Preload tracked fee_ids so existing fee_ids are always monitored
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT remote_fee_id FROM payment_first_fee_seen")
            tracked_fee_ids = [int(r["remote_fee_id"]) for r in cur.fetchall()]

    try:
        with factory() as rconn:
            with rconn.cursor() as rcur:
                # Sole payment source: students JOIN fees (monitors tracked fee_ids even when fee_id is unchanged)
                rcur.execute(
                    """
                    SELECT f.id, s.roll_no, f.total_fee, f.fee_paid, f.next_due,
                           s.name, s.class, s.board, s.phone, s.parent_name, s.secondary_contact,
                           s.batch, s.academic_year_from, s.academic_year_to
                    FROM public.students s
                    JOIN public.fees f ON f.roll_no = s.roll_no
                    WHERE f.id > %s OR f.id = ANY(%s)
                    ORDER BY f.id ASC
                    """,
                    (query_after_fee_id, tracked_fee_ids),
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
    unchanged_fees = 0
    first_unapproved_fid: int | None = None
    flagged_decreased_fees: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []

    # Sole detection phase: fees.fee_paid (students.roll_no = fees.roll_no)
    for frow in fee_rows:
        fid, r_no, f_total, f_paid, f_due, s_name, s_cls, s_brd, s_phone, s_pname, s_sec, batch, year_from, year_to = frow
        fid = int(fid)
        if test_only and (str(r_no) not in allowed_rolls):
            skipped_unapproved += 1
            if first_unapproved_fid is None:
                first_unapproved_fid = fid
            continue

        curr_paid = int(f_paid or 0)
        tot_fee_int = int(f_total or curr_paid)
        if curr_paid <= 0:
            unchanged_fees += 1
            continue

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT fee_paid, previous_fee_paid, last_delta, receipt_verification_status FROM payment_first_fee_seen WHERE remote_fee_id = %s",
                    (fid,),
                )
                seen_fee = cur.fetchone()
                if first_unapproved_fid is None:
                    cur.execute(
                        "UPDATE payment_first_sync_state SET last_synced_fee_id = GREATEST(last_synced_fee_id, %s) WHERE id = 1",
                        (fid,),
                    )

        prev_paid = int(seen_fee["fee_paid"]) if seen_fee else 0
        was_pending_fp_block = bool(
            seen_fee
            and seen_fee.get("receipt_verification_status") == "Payment recorded — receipt pending verification"
        )
        historical = is_historical_student(str(r_no))
        hist_entry = get_historical_baseline_entry(str(r_no)) if historical else None
        hist_baseline_paid = int(hist_entry["baseline_fee_paid"]) if hist_entry else 0

        # Strict Historical Record Protection: never run first-payment onboarding or issue
        # documents for previously recorded historical balances (even if seen_fee was missing or fee_id changed).
        if historical and seen_fee is None and curr_paid <= hist_baseline_paid:
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO payment_first_fee_seen (
                            remote_fee_id, roll_no, fee_paid, previous_fee_paid, total_fee,
                            last_delta, receipt_verification_status, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, 0, 'Historical Baseline (Protected)', NOW())
                        ON CONFLICT (remote_fee_id) DO NOTHING
                        """,
                        (fid, r_no, curr_paid, curr_paid, tot_fee_int),
                    )
            unchanged_fees += 1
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
                        (fid, r_no, prev_paid, prev_paid, tot_fee_int, delta, "Manual Verification Required"),
                    )
                    cur.execute(
                        "UPDATE students SET onboarding_status = %s, updated_at = NOW() WHERE ia_number = %s",
                        (flag_msg, r_no),
                    )
            flagged_decreased_fees.append(
                {
                    "fee_id": fid,
                    "ia_number": r_no,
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
                        (None if bal_val <= 0 else due_val, None if bal_val <= 0 else due_val, r_no, None if bal_val <= 0 else due_val),
                    )
            unchanged_fees += 1
            continue

        # Case: Positive fee_paid increase (or resuming previously held IA100/IA1009)
        prev_for_ack = 0 if (curr_paid == prev_paid and was_pending_fp_block) else prev_paid
        new_payment_amt = curr_paid - prev_for_ack
        event_ref = f"FEE-ACK-{fid}-{prev_for_ack}-TO-{curr_paid}"
        subjects = fee_subjects_by_roll.get(r_no, [])
        class_grade = str(s_cls or "10").strip()
        board = str(s_brd or "CBSE").strip()
        agreed_fee_val = float(tot_fee_int)
        paid_amt_val = float(new_payment_amt)
        next_due_str = f_due.isoformat() if hasattr(f_due, "isoformat") else (str(f_due) if f_due else None)
        acad_year = str(batch or (f"{year_from}-{year_to}" if year_from and year_to else "")).strip() or None

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM students WHERE ia_number = %s LIMIT 1", (r_no,))
                existing_student = cur.fetchone()
                cur.execute("SELECT COUNT(*) AS cnt FROM payments WHERE ia_number = %s", (r_no,))
                existing_pay_cnt = int((cur.fetchone() or {}).get("cnt") or 0)
                cur.execute("SELECT 1 FROM payments WHERE transaction_ref = %s LIMIT 1", (event_ref,))
                event_already_recorded = cur.fetchone() is not None

        if event_already_recorded:
            skipped += 1
            continue

        is_first_payment = existing_student is None or existing_pay_cnt == 0

        # Strict New-Record-Only Automation: existing/historical students ONLY receive
        # dashboard and payment balance updates — never DocuMind, Google Contacts, WhatsApp, or onboarding.
        if historical:
            bal_only = max(agreed_fee_val - float(curr_paid), 0.0)
            pstat_only = "Paid" if bal_only <= 0 else "Partial"
            if existing_student is None:
                upsert_paid_student_pending_verification(
                    fee_id=fid,
                    roll_no=r_no,
                    student_name=s_name or "Student",
                    parent_name=s_pname or "Parent",
                    raw_phone=s_phone or s_sec or "9000000000",
                    secondary_contact=s_sec,
                    class_grade=class_grade,
                    board=board,
                    subjects=subjects,
                    total_fee=agreed_fee_val,
                    fee_paid=float(curr_paid),
                    next_due=next_due_str,
                )
            else:
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            UPDATE students
                            SET agreed_fee = %s,
                                paid_amount = %s,
                                payment_status = %s,
                                next_due_date = %s,
                                academic_year = COALESCE(%s, academic_year),
                                is_historical = TRUE,
                                updated_at = NOW()
                            WHERE ia_number = %s
                            """,
                            (agreed_fee_val, float(curr_paid), pstat_only, None if bal_only <= 0 else next_due_str, acad_year, r_no),
                        )
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO payment_first_fee_seen (
                            remote_fee_id, roll_no, fee_paid, previous_fee_paid, total_fee,
                            last_delta, receipt_verification_status, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, 'Historical Balance Updated (Dashboard Only)', NOW())
                        ON CONFLICT (remote_fee_id) DO UPDATE
                            SET fee_paid = EXCLUDED.fee_paid,
                                previous_fee_paid = EXCLUDED.previous_fee_paid,
                                total_fee = EXCLUDED.total_fee,
                                last_delta = EXCLUDED.last_delta,
                                receipt_verification_status = EXCLUDED.receipt_verification_status,
                                updated_at = NOW()
                        """,
                        (fid, r_no, curr_paid, prev_for_ack, tot_fee_int, new_payment_amt),
                    )
                    cur.execute("UPDATE payment_first_sync_state SET synced_count = synced_count + 1 WHERE id = 1")
            processed += 1
            results.append(
                {
                    "fee_id": fid,
                    "ia_number": r_no,
                    "event_ref": event_ref,
                    "is_first_payment": False,
                    "new_payment": new_payment_amt,
                    "receipt_no": None,
                    "contact_sync_status": "Not Applicable (Historical)",
                    "whatsapp_invite_status": "skipped_historical_student",
                    "balance_fee": bal_only,
                }
            )
            continue

        if existing_student is None:
            adm_res = confirm_admission_and_first_payment(
                {
                    "ia_number": r_no,
                    "student_name": s_name or "Student",
                    "parent_name": s_pname or "Parent",
                    "parent_phone": s_phone or s_sec,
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
                    "whatsapp_consent": False,
                }
            )
            student_row = adm_res["student"]
            idempotent_pay = adm_res["idempotent_replay"]
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    if acad_year:
                        cur.execute("UPDATE students SET academic_year = %s WHERE ia_number = %s", (acad_year, r_no))
                    cur.execute(
                        "UPDATE payments SET notes = %s WHERE transaction_ref = %s",
                        ("Payment Acknowledgement (Cumulative Fee Sync)", event_ref),
                    )
        else:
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
                            onboarding_status = 'Completed',
                            updated_at = NOW()
                        WHERE ia_number = %s
                        RETURNING *
                        """,
                        (agreed_fee_val, float(curr_paid), new_pstat, None if new_bal <= 0 else next_due_str, acad_year, r_no),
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
                        "payment_detection_timestamp": datetime.now(timezone.utc).isoformat(),
                        "verification_status": "Cumulative Fee Sync (Pending Official Receipt)",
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

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE payment_first_sync_state SET last_run_at = NOW(), last_status = 'OK', last_error = NULL WHERE id = 1"
            )

    retried_contacts = await retry_failed_google_contacts(
        contacts_client=gc,
        test_only=test_only,
        allowed_rolls=allowed_rolls,
    )
    return {
        "status": "ok",
        "test_only": test_only,
        "new_payments": processed,
        "skipped_duplicates": skipped,
        "skipped_unapproved": skipped_unapproved,
        "unchanged_fees": unchanged_fees,
        "flagged_decreased_fees": flagged_decreased_fees,
        "retried_contacts": retried_contacts,
        "results": results,
    }


async def retry_failed_google_contacts(
    *,
    contacts_client: GoogleContactsClient | None = None,
    test_only: bool = True,
    allowed_rolls: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Automatically retry failed Google Contact syncs ONLY for eligible non-historical students (with retry limit & backoff)."""
    gc = contacts_client or GoogleContactsClient()
    retried: list[dict[str, Any]] = []
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT s.ia_number, gc.phone, gc.contact_name, s.contact_retry_count
                FROM google_contacts_sync gc
                JOIN students s
                  ON RIGHT(REGEXP_REPLACE(s.parent_phone, '[^0-9]', '', 'g'), 10)
                   = RIGHT(REGEXP_REPLACE(gc.phone, '[^0-9]', '', 'g'), 10)
                WHERE gc.sync_status = 'Failed'
                  AND s.documind_receipt_no IS NOT NULL
                  AND s.demo_run_id IS NULL
                  AND s.is_historical = FALSE
                  AND NOT EXISTS (
                      SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number
                  )
                  AND s.contact_retry_count < 5
                  AND (
                      s.contact_last_retry_at IS NULL
                      OR s.contact_last_retry_at <= NOW() - (INTERVAL '1 minute' * POWER(2, LEAST(s.contact_retry_count, 4)))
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
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE students SET contact_retry_count = contact_retry_count + 1, contact_last_retry_at = NOW() WHERE ia_number = %s",
                    (ia_num,),
                )
        try:
            res = await gc.sync_contact(name=row["contact_name"], raw_phone=row["phone"])
            retried.append({"ia_number": ia_num, "status": res.get("status"), "resource_name": res.get("resource_name")})
        except Exception as exc:
            retried.append({"ia_number": ia_num, "status": "Failed", "error": str(exc)[:120]})
    return retried


def _resolve_effective_whatsapp_consent(parent_phone: str, student_consent: Any) -> bool:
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
    if consent_rec and consent_rec.get("opt_out"):
        return False
    if consent_rec is not None:
        return bool(consent_rec.get("consent_granted")) or bool(student_consent)
    return bool(student_consent)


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

    dm = documind_client or DocuMindClient()
    wa = whatsapp_client or WhatsAppClient()
    effective_consent = _resolve_effective_whatsapp_consent(
        student_row["parent_phone"],
        student_row.get("whatsapp_consent"),
    )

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
            next_due_date or "Fully Paid",
        ],
        consent_granted=effective_consent,
        document_bytes=pdf_bytes,
        document_filename=f"{ack_ref}.pdf",
        document_id=str(doc_id) if doc_id else None,
        ia_number=student_row["ia_number"],
        idempotency_key=f"wa-ack:{student_row['ia_number']}:{event_ref}",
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
        contact_status = "Held (Stage 3 Approval Pending)"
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
            resolved_batch = resolve_batch_label(
                batch=batch,
                academic_year_from=year_from,
                academic_year_to=year_to,
                academic_year=student_row.get("academic_year"),
            )
            group_key = f"{board}|{class_grade}|{subj_code}|{resolved_batch}".lower()
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT 1 FROM whatsapp_group_invite_log WHERE ia_number = %s AND group_key = %s",
                        (student_row["ia_number"], group_key),
                    )
                    already_invited = cur.fetchone() is not None
                    grp_row = find_matching_group(
                        cur,
                        board=board,
                        class_grade=class_grade,
                        subjects=subjects,
                        batch=resolved_batch,
                    )
            effective_consent = _resolve_effective_whatsapp_consent(
                student_row["parent_phone"],
                student_row.get("whatsapp_consent"),
            )

            if already_invited:
                wa_status = "skipped_already_invited"
            elif not grp_row or not grp_row.get("group_invite_link"):
                wa_status = "pending_group_configuration"
            else:
                wa_resp = await wa.send_template_message(
                    to_phone=student_row["parent_phone"],
                    template_name="class_group_invitation",
                    body_params=[
                        student_row["parent_name"],
                        f"Class {class_grade} - {board}",
                        student_row["student_name"],
                        student_row["ia_number"],
                        grp_row["group_invite_link"],
                    ],
                    consent_granted=effective_consent,
                    ia_number=student_row["ia_number"],
                    idempotency_key=f"wa-grp:{student_row['ia_number']}:{group_key}",
                )
                wa_status = str(wa_resp.get("status") or "skipped")
                if wa_status in ("sent", "mock_sent", "api_accepted"):
                    with get_db_conn() as conn:
                        with conn.cursor() as cur:
                            cur.execute(
                                """
                                INSERT INTO whatsapp_group_invite_log (ia_number, group_key, status, wamid)
                                VALUES (%s, %s, %s, %s)
                                ON CONFLICT (ia_number, group_key) DO NOTHING
                                """,
                                (student_row["ia_number"], group_key, wa_status, wa_resp.get("message_id")),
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
    transaction_ref: str,
    doc_id: str | None = None,
    receipt_no: str | None = None,
    *,
    contacts_client: GoogleContactsClient | None = None,
    whatsapp_client: WhatsAppClient | None = None,
) -> dict[str, Any]:
    """
    Automatically resume Google Contact saving and WhatsApp group invitation
    after a failed receipt is recovered in billing_queue.
    """
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT remote_payment_id, ia_number, contact_sync_status, is_first_payment,
                       academic_year_from, academic_year_to, batch
                FROM payment_first_sync_seen
                WHERE transaction_ref = %s
                LIMIT 1
                """,
                (transaction_ref,),
            )
            seen = cur.fetchone()
            if not seen or seen.get("contact_sync_status") != "Held (Receipt Pending)":
                return {"status": "not_held"}
            if is_historical_student(seen["ia_number"]):
                return {"status": "blocked_historical_student"}
            cur.execute("SELECT * FROM students WHERE ia_number = %s LIMIT 1", (seen["ia_number"],))
            student_row = cur.fetchone()
    if not student_row:
        return {"status": "student_not_found"}

    contact_status, wa_status = await _complete_post_receipt_onboarding(
        student_row=student_row,
        subjects=student_row.get("subjects") or [],
        year_from=seen.get("academic_year_from"),
        year_to=seen.get("academic_year_to"),
        batch=seen.get("batch"),
        is_first_payment=bool(seen.get("is_first_payment")),
        contacts_client=contacts_client,
        whatsapp_client=whatsapp_client,
    )
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE payment_first_sync_seen
                SET documind_document_id = COALESCE(%s, documind_document_id),
                    documind_receipt_no = COALESCE(%s, documind_receipt_no),
                    contact_sync_status = %s,
                    whatsapp_invite_status = %s
                WHERE remote_payment_id = %s
                """,
                (doc_id, receipt_no, contact_status, wa_status, seen["remote_payment_id"]),
            )
    return {"status": "resumed", "contact_sync_status": contact_status, "whatsapp_invite_status": wa_status}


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
