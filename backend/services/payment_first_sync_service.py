"""
Payment-First Automation Service (Railway PostgreSQL Read-Only).
- Automation starts ONLY after the first confirmed payment (public.fee_payments, amount_paid > 0).
- Ignores unpaid enquiries, admission drafts without payment, and historical baseline payments.
- Execution order per confirmed payment:
  1. Retrieve admission, student, fee, and subject details from Railway (read-only).
  2. Add or update student in the local dashboard (agreed fee, paid amount, pending balance, next_due).
  3. Generate downloadable DocuMind invoice/receipt (or enqueue in billing_queue on failure).
  4. Save Google Contact (StudentName Board ClassSubject Batch) ONLY after receipt/document is available.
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
                       baseline_max_fee_id, last_synced_fee_id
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
    }


def initialize_payment_baseline(conn_factory: Callable[[], Any] | None = None) -> dict[str, Any]:
    state = get_payment_sync_state()
    if state.get("baseline_initialized"):
        return {"status": "already_initialized", **state}

    factory = conn_factory or _open_railway_readonly_conn
    try:
        with factory() as rconn:
            with rconn.cursor() as rcur:
                rcur.execute("SELECT COALESCE(MAX(id), 0), COUNT(*) FROM public.fee_payments;")
                max_pid, total_cnt = rcur.fetchone()

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE payment_first_sync_state
                    SET baseline_initialized = TRUE,
                        baseline_max_payment_id = %s,
                        baseline_payment_count = %s,
                        baseline_initialized_at = NOW(),
                        last_synced_payment_id = %s,
                        last_run_at = NOW(),
                        last_status = 'Baseline Recorded',
                        last_error = NULL
                    WHERE id = 1
                    """,
                    (int(max_pid or 0), int(total_cnt or 0), int(max_pid or 0)),
                )
        return {
            "status": "baseline_recorded",
            "baseline_max_payment_id": int(max_pid or 0),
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
            cur.execute("SELECT id, documind_receipt_no FROM students WHERE ia_number = %s LIMIT 1", (roll_no,))
            existing = cur.fetchone()
            if existing:
                cur.execute(
                    """
                    UPDATE students
                    SET agreed_fee = %s,
                        paid_amount = %s,
                        payment_status = %s,
                        next_due_date = %s,
                        onboarding_status = %s,
                        updated_at = NOW()
                    WHERE ia_number = %s
                    RETURNING ia_number, agreed_fee, paid_amount, balance_fee, payment_status, next_due_date, onboarding_status
                    """,
                    (agreed, paid, pay_status, due_val, pending_msg, roll_no),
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
                    %s, FALSE, %s,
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

    # Preload seen fee_payments IDs and tracked fee_ids so existing fee_ids are always monitored
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT remote_payment_id FROM payment_first_sync_seen")
            seen_payment_ids = {int(r["remote_payment_id"]) for r in cur.fetchall()}
            cur.execute("SELECT remote_fee_id FROM payment_first_fee_seen")
            tracked_fee_ids = [int(r["remote_fee_id"]) for r in cur.fetchall()]

    try:
        with factory() as rconn:
            with rconn.cursor() as rcur:
                # Query 1: Paid/tracked students from students JOIN fees (monitors tracked fee_ids even when fee_id is unchanged)
                rcur.execute(
                    """
                    SELECT f.id, s.roll_no, f.total_fee, f.fee_paid, f.next_due,
                           s.name, s.class, s.board, s.phone, s.parent_name, s.secondary_contact
                    FROM public.students s
                    JOIN public.fees f ON f.roll_no = s.roll_no
                    WHERE f.id > %s OR f.id = ANY(%s)
                    ORDER BY f.id ASC
                    """,
                    (query_after_fee_id, tracked_fee_ids),
                )
                fee_rows = rcur.fetchall()

                fee_subjects_by_roll: dict[str, list[str]] = {}
                unprocessed_fp_by_fee: dict[int, int] = {}
                for frow in fee_rows:
                    fid, r_no = int(frow[0]), frow[1]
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
                    rcur.execute(
                        "SELECT COALESCE(MAX(id), 0) FROM public.fee_payments WHERE fee_id = %s AND amount_paid > 0;",
                        (fid,),
                    )
                    unprocessed_fp_by_fee[fid] = int((rcur.fetchone() or [0])[0] or 0)

                # Query 2: Authoritative individual confirmed payment transactions
                rcur.execute(
                    """
                    SELECT fp.id, fp.fee_id, s.roll_no, fp.amount_paid, fp.total_paid, fp.balance,
                           fp.payment_date, fp.next_due, fp.created_at,
                           f.total_fee, f.fee_paid, f.next_due,
                           s.name, s.class, s.board, s.phone, s.parent_name, s.secondary_contact,
                           s.batch, s.academic_year_from, s.academic_year_to
                    FROM public.students s
                    JOIN public.fees f ON f.roll_no = s.roll_no
                    JOIN public.fee_payments fp ON fp.fee_id = f.id AND fp.roll_no = s.roll_no
                    WHERE fp.id > %s AND fp.amount_paid > 0
                    ORDER BY fp.id ASC
                    """,
                    (query_after_id,),
                )
                rows = rcur.fetchall()

                subjects_by_roll: dict[str, list[str]] = {}
                prior_counts_by_pid: dict[int, int] = {}
                for row in rows:
                    pid = int(row[0])
                    r_no = row[2]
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
                    rcur.execute(
                        "SELECT COUNT(*) FROM public.fee_payments WHERE roll_no = %s AND id < %s AND amount_paid > 0;",
                        (r_no, pid),
                    )
                    prior_counts_by_pid[pid] = int((rcur.fetchone() or [0])[0] or 0)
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
    allowed_pids = {int(x.strip()) for x in (settings.geniecampus_payment_allowed_payment_ids or "").split(",") if x.strip().isdigit()}

    # Unchanged/decreased/increased delta tracking variables
    processed = 0
    skipped = 0
    skipped_unapproved = 0
    unchanged_fees = 0
    first_unapproved_pid: int | None = None
    first_unapproved_fid: int | None = None
    pending_verification_students: list[dict[str, Any]] = []
    flagged_decreased_fees: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []

    # Phase 1: Delta detection on fees.fee_paid (students.roll_no = fees.roll_no)
    for frow in fee_rows:
        fid, r_no, f_total, f_paid, f_due, s_name, s_cls, s_brd, s_phone, s_pname, s_sec = frow
        fid = int(fid)
        if test_only and (str(r_no) not in allowed_rolls):
            if first_unapproved_fid is None:
                first_unapproved_fid = fid
            continue

        curr_paid = int(f_paid or 0)
        tot_fee_int = int(f_total or curr_paid)
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT fee_paid, previous_fee_paid, receipt_verification_status FROM payment_first_fee_seen WHERE remote_fee_id = %s",
                    (fid,),
                )
                seen_fee = cur.fetchone()
                if first_unapproved_fid is None:
                    cur.execute(
                        "UPDATE payment_first_sync_state SET last_synced_fee_id = GREATEST(last_synced_fee_id, %s) WHERE id = 1",
                        (fid,),
                    )

        prev_paid = int(seen_fee["fee_paid"]) if seen_fee else 0

        # Case: Unchanged fee_paid -> sync next_due_date if updated, no payment/receipt automation
        if curr_paid == prev_paid:
            if curr_paid > 0:
                due_val = f_next_due.isoformat() if hasattr(f_next_due, "isoformat") else (str(f_next_due) if f_next_due else None)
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

        # Case: Increased fee_paid (0 -> positive initial payment, or subsequent increase)
        new_payment_amt = curr_paid - prev_paid
        is_initial_increase = prev_paid == 0
        max_fp_for_fee = unprocessed_fp_by_fee.get(fid, 0)
        has_new_authoritative_fp = max_fp_for_fee > baseline_max and max_fp_for_fee not in seen_payment_ids

        if not has_new_authoritative_fp:
            due_str = f_due.isoformat() if hasattr(f_due, "isoformat") else (str(f_due) if f_due else None)
            stu_dash = upsert_paid_student_pending_verification(
                fee_id=fid,
                roll_no=r_no,
                student_name=s_name or "Student",
                parent_name=s_pname or "Parent",
                raw_phone=s_phone or s_sec,
                secondary_contact=s_sec,
                class_grade=str(s_cls or "10").strip(),
                board=str(s_brd or "CBSE").strip(),
                subjects=fee_subjects_by_roll.get(r_no, []),
                total_fee=float(tot_fee_int),
                fee_paid=float(curr_paid),
                next_due=due_str,
            )
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO payment_first_fee_seen (remote_fee_id, roll_no, fee_paid, previous_fee_paid, total_fee, last_delta, receipt_verification_status, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                        ON CONFLICT (remote_fee_id) DO UPDATE
                            SET fee_paid = EXCLUDED.fee_paid,
                                previous_fee_paid = EXCLUDED.previous_fee_paid,
                                total_fee = EXCLUDED.total_fee,
                                last_delta = EXCLUDED.last_delta,
                                receipt_verification_status = EXCLUDED.receipt_verification_status,
                                updated_at = NOW()
                        """,
                        (fid, r_no, curr_paid, prev_paid, tot_fee_int, new_payment_amt, "Payment recorded — receipt pending verification"),
                    )
            pending_verification_students.append(
                {
                    "fee_id": fid,
                    "ia_number": r_no,
                    "is_initial_payment": is_initial_increase,
                    "previous_fee_paid": prev_paid,
                    "current_fee_paid": curr_paid,
                    "new_payment": new_payment_amt,
                    "agreed_fee": float(stu_dash["agreed_fee"]),
                    "paid_amount": float(stu_dash["paid_amount"]),
                    "balance_fee": float(stu_dash["balance_fee"]),
                    "payment_status": stu_dash["payment_status"],
                    "next_due_date": str(stu_dash["next_due_date"]) if stu_dash.get("next_due_date") else None,
                    "onboarding_status": stu_dash["onboarding_status"],
                }
            )
        else:
            # Authoritative fee_payments row exists; Phase 2 will issue receipt & update fee_seen
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO payment_first_fee_seen (remote_fee_id, roll_no, fee_paid, previous_fee_paid, total_fee, last_delta, receipt_verification_status, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                        ON CONFLICT (remote_fee_id) DO UPDATE
                            SET fee_paid = EXCLUDED.fee_paid,
                                previous_fee_paid = EXCLUDED.previous_fee_paid,
                                total_fee = EXCLUDED.total_fee,
                                last_delta = EXCLUDED.last_delta,
                                receipt_verification_status = EXCLUDED.receipt_verification_status,
                                updated_at = NOW()
                        """,
                        (fid, r_no, curr_paid, prev_paid, tot_fee_int, new_payment_amt, "Verified"),
                    )

    for row in rows:
        (
            payment_id,
            fee_id,
            roll_no,
            amount_paid,
            total_paid,
            balance,
            payment_date,
            payment_next_due,
            _created_at,
            total_fee,
            _fee_paid,
            fee_next_due,
            student_name,
            class_grade_raw,
            board_raw,
            phone,
            parent_name,
            secondary_contact,
            batch,
            year_from,
            year_to,
        ) = row

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM payment_first_sync_seen WHERE remote_payment_id = %s",
                    (int(payment_id),),
                )
                already_seen = cur.fetchone() is not None
        if already_seen:
            skipped += 1
            if first_unapproved_pid is None:
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "UPDATE payment_first_sync_state SET last_synced_payment_id = GREATEST(last_synced_payment_id, %s) WHERE id = 1",
                            (int(payment_id),),
                        )
            continue

        if test_only and (str(roll_no) not in allowed_rolls) and (int(payment_id) not in allowed_pids):
            skipped_unapproved += 1
            if first_unapproved_pid is None:
                first_unapproved_pid = int(payment_id)
            continue

        tx_ref = f"GC-PAY-{payment_id}"
        subjects = subjects_by_roll.get(roll_no, [])
        class_grade = str(class_grade_raw or "10").strip()
        board = str(board_raw or "CBSE").strip()
        agreed_fee_val = float(total_fee or (float(total_paid or 0) + float(balance or 0)))
        paid_amt_val = float(amount_paid or 0)
        next_due = payment_next_due or fee_next_due
        next_due_str = next_due.isoformat() if hasattr(next_due, "isoformat") else (str(next_due) if next_due else None)

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM students WHERE ia_number = %s LIMIT 1", (roll_no,))
                existing_student = cur.fetchone()
                cur.execute("SELECT COUNT(*) AS cnt FROM payments WHERE ia_number = %s", (roll_no,))
                existing_pay_cnt = int((cur.fetchone() or {}).get("cnt") or 0)

        prior_railway_cnt = prior_counts_by_pid.get(int(payment_id), 0)
        is_authoritative_first = (
            prior_railway_cnt == 0
            and float(total_paid if total_paid is not None else paid_amt_val) <= paid_amt_val + 0.01
        )
        target_total_paid = float(total_paid if total_paid is not None else paid_amt_val)
        if existing_student is None:
            adm_res = confirm_admission_and_first_payment(
                {
                    "ia_number": roll_no,
                    "student_name": student_name or "Student",
                    "parent_name": parent_name or "Parent",
                    "parent_phone": phone or secondary_contact,
                    "student_phone": _safe_optional_phone(secondary_contact),
                    "class_grade": class_grade,
                    "board": board,
                    "subjects": subjects,
                    "agreed_fee": agreed_fee_val,
                    "paid_amount": paid_amt_val,
                    "total_terms": 3,
                    "next_due_date": next_due_str,
                    "transaction_ref": tx_ref,
                    "idempotency_key": tx_ref,
                    "admission_status": "Converted",
                    "payment_verified": True,
                    "whatsapp_consent": False,
                }
            )
            student_row = adm_res["student"]
            idempotent_pay = adm_res["idempotent_replay"]
        elif existing_pay_cnt == 0 or float(existing_student["paid_amount"] or 0) >= target_total_paid - 0.01:
            # Student's paid_amount was already updated via fees.fee_paid delta detection;
            # reconcile the authoritative fee_payments transaction without double-counting paid_amount.
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    new_paid = target_total_paid
                    new_bal = max(agreed_fee_val - new_paid, 0.0)
                    new_pstat = "Paid" if new_bal <= 0 else "Partial"
                    cur.execute(
                        """
                        INSERT INTO payments (
                            student_id, ia_number, installment_no, amount, payment_method,
                            transaction_ref, verified
                        )
                        VALUES (%s, %s, %s, %s, 'UPI', %s, TRUE)
                        ON CONFLICT (transaction_ref) DO NOTHING
                        """,
                        (existing_student["id"], roll_no, existing_pay_cnt + 1, paid_amt_val, tx_ref),
                    )
                    cur.execute(
                        """
                        UPDATE students
                        SET agreed_fee = %s,
                            paid_amount = %s,
                            payment_status = %s,
                            next_due_date = %s,
                            onboarding_status = 'Completed',
                            updated_at = NOW()
                        WHERE ia_number = %s
                        RETURNING *
                        """,
                        (agreed_fee_val, new_paid, new_pstat, None if new_bal <= 0 else next_due_str, roll_no),
                    )
                    student_row = cur.fetchone()
            idempotent_pay = False
        else:
            inst_res = record_subsequent_installment(
                {
                    "ia_number": roll_no,
                    "amount": paid_amt_val,
                    "transaction_ref": tx_ref,
                    "payment_method": "UPI",
                    "next_due_date": next_due_str,
                    "payment_verified": True,
                }
            )
            student_row = inst_res["student"]
            idempotent_pay = inst_res["idempotent_replay"]

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM payments WHERE ia_number = %s",
                    (student_row["ia_number"],),
                )
                inst_no = int((cur.fetchone() or {}).get("cnt") or 1)

        balance_val = float(
            student_row["balance_fee"]
            if student_row.get("balance_fee") is not None
            else max(float(student_row["agreed_fee"]) - float(student_row["paid_amount"]), 0.0)
        )

        # Step 4: Generate downloadable DocuMind invoice/receipt
        doc_id = ""
        receipt_no = ""
        pdf_url = ""
        receipt_ok = False
        if not idempotent_pay:
            try:
                dm_resp = await dm.create_receipt(
                    {
                        "ia_number": student_row["ia_number"],
                        "student_name": student_row["student_name"],
                        "customer_name": student_row["parent_name"],
                        "parent_phone": student_row["parent_phone"],
                        "class_board": f"Class {student_row['class_grade']} - {student_row['board']}",
                        "agreed_fee": float(student_row["agreed_fee"]),
                        "amount_paid": paid_amt_val,
                        "total_paid_amount": float(student_row["paid_amount"]),
                        "balance_fee": balance_val,
                        "installment_number": inst_no,
                        "transaction_ref": tx_ref,
                        "payment_method": "UPI",
                        "payment_date": (
                            payment_date.isoformat()
                            if hasattr(payment_date, "isoformat")
                            else datetime.now(timezone.utc).date().isoformat()
                        ),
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
                                (doc_id or None, receipt_no or None, pdf_url or None, tx_ref),
                            )
                            cur.execute(
                                """
                                UPDATE students
                                SET documind_document_id = %s,
                                    documind_receipt_no = %s,
                                    receipt_pdf_url = %s,
                                    updated_at = NOW()
                                WHERE ia_number = %s
                                """,
                                (doc_id or None, receipt_no or None, pdf_url or None, student_row["ia_number"]),
                            )
                            cur.execute(
                                """
                                UPDATE payment_first_fee_seen
                                SET receipt_verification_status = 'Verified',
                                    updated_at = NOW()
                                WHERE remote_fee_id = %s
                                """,
                                (int(fee_id),),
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
                    transaction_ref=tx_ref,
                    installment_number=inst_no,
                    error=dm_exc,
                )

        # Step 5 & 6: Save Google Contact & send WhatsApp group invitation ONLY after receipt is available
        if receipt_ok:
            contact_status, wa_status = await _complete_post_receipt_onboarding(
                student_row=student_row,
                subjects=subjects,
                year_from=year_from,
                year_to=year_to,
                batch=batch,
                is_first_payment=is_authoritative_first,
                contacts_client=gc,
                whatsapp_client=wa,
            )
        else:
            contact_status = "Held (Receipt Pending)"
            wa_status = "held_receipt_pending" if is_authoritative_first else "skipped_subsequent_payment"

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO payment_first_sync_seen (
                        remote_payment_id, fee_id, roll_no, ia_number, transaction_ref,
                        documind_document_id, documind_receipt_no, contact_sync_status, whatsapp_invite_status,
                        is_first_payment, academic_year_from, academic_year_to, batch
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (remote_payment_id) DO NOTHING
                    """,
                    (
                        int(payment_id),
                        int(fee_id),
                        roll_no,
                        student_row["ia_number"],
                        tx_ref,
                        doc_id or None,
                        receipt_no or None,
                        contact_status,
                        wa_status,
                        is_authoritative_first,
                        year_from,
                        year_to,
                        batch,
                    ),
                )
                if first_unapproved_pid is None:
                    cur.execute(
                        """
                        UPDATE payment_first_sync_state
                        SET last_synced_payment_id = GREATEST(last_synced_payment_id, %s),
                            synced_count = synced_count + 1
                        WHERE id = 1
                        """,
                        (int(payment_id),),
                    )
                else:
                    cur.execute(
                        "UPDATE payment_first_sync_state SET synced_count = synced_count + 1 WHERE id = 1"
                    )

        processed += 1
        results.append(
            {
                "payment_id": payment_id,
                "ia_number": student_row["ia_number"],
                "is_first_payment": is_authoritative_first,
                "receipt_no": receipt_no or None,
                "contact_sync_status": contact_status,
                "whatsapp_invite_status": wa_status,
                "balance_fee": balance_val,
            }
        )

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE payment_first_sync_state SET last_run_at = NOW(), last_status = 'OK', last_error = NULL WHERE id = 1"
            )
    return {
        "status": "ok",
        "test_only": test_only,
        "new_payments": processed,
        "skipped_duplicates": skipped,
        "skipped_unapproved": skipped_unapproved,
        "unchanged_fees": unchanged_fees,
        "pending_verification_students": pending_verification_students,
        "flagged_decreased_fees": flagged_decreased_fees,
        "results": results,
    }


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
    try:
        c_res = await gc.sync_contact(
            name=contact_name,
            raw_phone=student_row["parent_phone"],
        )
        contact_status = str(c_res.get("status") or "Saved")
    except Exception as c_exc:
        contact_status = f"Failed: {str(c_exc)[:120]}"

    wa_status = "skipped_subsequent_payment"
    if is_first_payment:
        group_key = f"{class_grade}|{board}".lower()
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM whatsapp_group_invite_log WHERE ia_number = %s AND group_key = %s",
                    (student_row["ia_number"], group_key),
                )
                already_invited = cur.fetchone() is not None
                cur.execute(
                    "SELECT group_invite_link FROM group_directory WHERE LOWER(class_grade) = LOWER(%s) AND LOWER(board) = LOWER(%s) AND active = TRUE LIMIT 1",
                    (class_grade, board),
                )
                grp_row = cur.fetchone()
        if already_invited:
            wa_status = "skipped_already_invited"
        elif not grp_row or not grp_row.get("group_invite_link"):
            wa_status = "skipped_no_group_link"
        else:
            wa_resp = await wa.send_template_message(
                to_phone=student_row["parent_phone"],
                template_name="class_group_invitation",
                body_params=[student_row["student_name"], f"Class {class_grade} - {board}", grp_row["group_invite_link"]],
                consent_granted=bool(student_row.get("whatsapp_consent")),
            )
            wa_status = str(wa_resp.get("status") or "skipped")
            if wa_status in ("sent", "mock_sent"):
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
