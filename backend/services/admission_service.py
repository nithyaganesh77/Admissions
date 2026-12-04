import json
from datetime import date
from decimal import Decimal
from typing import Any

from api.config import get_settings
from api.db import get_db_conn
from api.security import generate_activation_token, mask_phone, normalize_indian_phone, sanitize_text


def _serialize_student(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for k, v in out.items():
        if isinstance(v, Decimal):
            out[k] = float(v)
        elif isinstance(v, date):
            out[k] = v.isoformat()
        elif hasattr(v, "hex"):
            out[k] = str(v)
    return out


def confirm_admission_and_first_payment(payload: dict[str, Any]) -> dict[str, Any]:
    """
    Idempotently create an admission record, generate a transaction-safe IA number,
    record the first payment, and generate an expiring activation token.
    """
    if payload.get("admission_status") != "Converted":
        raise ValueError("Admission status must be 'Converted'")
    if not payload.get("payment_verified", False):
        raise ValueError("Payment event is not verified")

    first_payment = Decimal(str(payload["paid_amount"]))
    if first_payment <= 0:
        raise ValueError("First payment amount must be greater than zero")

    gross_fee = Decimal(str(payload.get("gross_fee") or payload["agreed_fee"]))
    discount_amount = Decimal(str(payload.get("discount_amount", 0)))
    agreed_fee = max(gross_fee - discount_amount, Decimal("0"))
    if first_payment > agreed_fee:
        raise ValueError("Paid amount cannot exceed agreed fee")

    parent_phone = normalize_indian_phone(payload["parent_phone"])
    student_phone = (
        normalize_indian_phone(payload["student_phone"])
        if payload.get("student_phone")
        else None
    )
    student_name = sanitize_text(payload["student_name"])
    parent_name = sanitize_text(payload["parent_name"])
    class_grade = sanitize_text(str(payload["class_grade"]))
    board = sanitize_text(payload["board"])
    subjects = [sanitize_text(s) for s in payload.get("subjects", []) if s]
    total_terms = int(payload.get("total_terms", 1))
    tx_ref = sanitize_text(payload["transaction_ref"])
    idempotency_key = sanitize_text(payload.get("idempotency_key") or tx_ref)
    next_due_date = payload.get("next_due_date") or None
    if agreed_fee - first_payment <= 0:
        next_due_date = None

    settings = get_settings()
    raw_token, token_hash, token_expires_at = generate_activation_token(
        settings.activation_token_expire_hours
    )

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            # 1. Idempotency check
            cur.execute(
                """
                SELECT s.*, g.whatsapp_group_jid, g.group_invite_link
                FROM students s
                LEFT JOIN group_directory g
                  ON LOWER(g.class_grade) = LOWER(s.class_grade)
                 AND LOWER(g.board) = LOWER(s.board)
                 AND g.active = TRUE
                WHERE s.idempotency_key = %s
                LIMIT 1
                """,
                (idempotency_key,),
            )
            existing = cur.fetchone()
            if existing:
                return {
                    "idempotent_replay": True,
                    "student": _serialize_student(existing),
                    "activation_url": None,
                    "masked_parent_phone": mask_phone(existing["parent_phone"]),
                }

            # 2. Preserve GenieCampus-issued IA number if provided; otherwise generate local IA number
            supplied_ia = sanitize_text(payload.get("ia_number") or payload.get("student_id") or "")
            if supplied_ia:
                ia_number = supplied_ia
                cur.execute("SELECT id FROM students WHERE ia_number = %s LIMIT 1", (ia_number,))
                if cur.fetchone():
                    raise ValueError(f"Student with IA number {ia_number} already exists; use installment endpoint for subsequent payments.")
            else:
                cur.execute("SELECT next_ia_number(EXTRACT(YEAR FROM CURRENT_DATE)::INT) AS ia_number")
                ia_number = cur.fetchone()["ia_number"]

            payment_status = "Paid" if (agreed_fee - first_payment) == 0 else "Partial"

            # 3. Insert student admission
            cur.execute(
                """
                INSERT INTO students (
                    ia_number, enquiry_id, student_name, parent_name, class_grade, board,
                    subjects, parent_phone, student_phone, whatsapp_consent,
                    gross_fee, discount_amount, agreed_fee, paid_amount,
                    total_terms, next_due_date, payment_status, admission_status,
                    onboarding_status, activation_token_hash, activation_token_expires_at,
                    idempotency_key, demo_run_id
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, 'Converted',
                    'In Progress', %s, %s, %s, %s
                )
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING *
                """,
                (
                    ia_number,
                    payload.get("enquiry_id"),
                    student_name,
                    parent_name,
                    class_grade,
                    board,
                    subjects,
                    parent_phone,
                    student_phone,
                    bool(payload.get("whatsapp_consent", False)),
                    gross_fee,
                    discount_amount,
                    agreed_fee,
                    first_payment,
                    total_terms,
                    next_due_date,
                    payment_status,
                    token_hash,
                    token_expires_at,
                    idempotency_key,
                    payload.get("demo_run_id"),
                ),
            )
            student = cur.fetchone()
            if student is None:
                cur.execute("SELECT * FROM students WHERE idempotency_key = %s LIMIT 1", (idempotency_key,))
                existing = cur.fetchone()
                cur.execute(
                    "SELECT * FROM payments WHERE student_id = %s ORDER BY installment_no ASC LIMIT 1",
                    (existing["id"],),
                )
                pay = cur.fetchone()
                return {
                    "action": "existing",
                    "idempotent_replay": True,
                    "student": _serialize_student(existing),
                    "payment_id": str(pay["id"]) if pay else None,
                    "activation_url": None,
                }

            # 4. Record first payment transaction
            cur.execute(
                """
                INSERT INTO payments (
                    student_id, ia_number, transaction_ref, installment_no,
                    amount, payment_method, verified, notes
                )
                VALUES (%s, %s, %s, 1, %s, %s, TRUE, 'First installment payment')
                RETURNING id
                """,
                (
                    student["id"],
                    ia_number,
                    tx_ref,
                    first_payment,
                    sanitize_text(payload.get("payment_method", "UPI")),
                ),
            )
            payment_id = str(cur.fetchone()["id"])

            # 5. Mark linked enquiry as Converted if provided
            if payload.get("enquiry_id"):
                cur.execute(
                    "UPDATE enquiries SET followup_status = 'Converted', updated_at = NOW() WHERE id = %s",
                    (payload["enquiry_id"],),
                )

            # 6. Lookup WhatsApp batch group
            cur.execute(
                """
                SELECT whatsapp_group_jid, group_invite_link
                FROM group_directory
                WHERE LOWER(class_grade) = LOWER(%s) AND LOWER(board) = LOWER(%s) AND active = TRUE
                LIMIT 1
                """,
                (class_grade, board),
            )
            group = cur.fetchone() or {}

            student_dict = _serialize_student(student)
            student_dict["whatsapp_group_jid"] = group.get("whatsapp_group_jid")
            student_dict["group_invite_link"] = group.get("group_invite_link")

            activation_url = f"{settings.geniecampus_portal_url}?ia={ia_number}&token={raw_token}"

            return {
                "idempotent_replay": False,
                "payment_id": payment_id,
                "student": student_dict,
                "activation_url": activation_url,
                "masked_parent_phone": mask_phone(parent_phone),
            }


def record_subsequent_installment(payload: dict[str, Any]) -> dict[str, Any]:
    """Record a subsequent installment payment without creating a duplicate admission."""
    if not payload.get("payment_verified", False):
        raise ValueError("Payment event is not verified")

    ia_number = sanitize_text(payload["ia_number"])
    tx_ref = sanitize_text(payload["transaction_ref"])
    amount = Decimal(str(payload["amount"]))
    if amount <= 0:
        raise ValueError("Payment amount must be positive")

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            # Idempotency check on transaction_ref
            cur.execute("SELECT * FROM payments WHERE transaction_ref = %s LIMIT 1", (tx_ref,))
            existing_pay = cur.fetchone()
            if existing_pay:
                cur.execute("SELECT * FROM students WHERE ia_number = %s", (ia_number,))
                stu = cur.fetchone()
                return {
                    "idempotent_replay": True,
                    "payment_id": str(existing_pay["id"]),
                    "student": _serialize_student(stu) if stu else None,
                }

            cur.execute("SELECT * FROM students WHERE ia_number = %s FOR UPDATE", (ia_number,))
            student = cur.fetchone()
            if not student:
                raise LookupError(f"Student {ia_number} not found")

            current_balance = Decimal(str(student["balance_fee"]))
            if amount > current_balance:
                raise ValueError(f"Payment {amount} exceeds remaining balance {current_balance}")

            cur.execute("SELECT COALESCE(MAX(installment_no), 0) + 1 AS next_no FROM payments WHERE student_id = %s", (student["id"],))
            installment_no = cur.fetchone()["next_no"]

            cur.execute(
                """
                INSERT INTO payments (student_id, ia_number, transaction_ref, installment_no, amount, payment_method, verified, notes)
                VALUES (%s, %s, %s, %s, %s, %s, TRUE, %s)
                RETURNING id
                """,
                (
                    student["id"],
                    ia_number,
                    tx_ref,
                    installment_no,
                    amount,
                    sanitize_text(payload.get("payment_method", "UPI")),
                    sanitize_text(payload.get("notes", f"Installment #{installment_no}")),
                ),
            )
            payment_id = str(cur.fetchone()["id"])

            new_paid = Decimal(str(student["paid_amount"])) + amount
            new_balance = max(Decimal(str(student["agreed_fee"])) - new_paid, Decimal("0"))
            new_status = "Paid" if new_balance == 0 else "Partial"
            next_due = None if new_balance == 0 else (payload.get("next_due_date") or student["next_due_date"])

            cur.execute(
                """
                UPDATE students
                SET paid_amount = %s,
                    payment_status = %s,
                    next_due_date = %s,
                    updated_at = NOW()
                WHERE id = %s
                RETURNING *
                """,
                (new_paid, new_status, next_due, student["id"]),
            )
            updated_student = cur.fetchone()

            return {
                "idempotent_replay": False,
                "payment_id": payment_id,
                "installment_no": installment_no,
                "student": _serialize_student(updated_student),
            }


def get_due_reminders(before_days: int = 3, overdue_interval_days: int = 3) -> list[dict[str, Any]]:
    """Return students due for payment reminders (3 days before, on due date, or overdue)."""
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ia_number, student_name, parent_name, parent_phone, class_grade, board,
                       agreed_fee, paid_amount, balance_fee, next_due_date, whatsapp_consent,
                       CASE
                           WHEN next_due_date = CURRENT_DATE + (%s || ' days')::INTERVAL THEN 'before_due'
                           WHEN next_due_date = CURRENT_DATE THEN 'on_due'
                           WHEN next_due_date < CURRENT_DATE THEN 'overdue'
                       END AS reminder_type
                FROM students
                WHERE balance_fee > 0
                  AND next_due_date IS NOT NULL
                  AND (last_reminder_sent_at IS NULL OR last_reminder_sent_at::date < CURRENT_DATE)
                  AND (
                      next_due_date = CURRENT_DATE + (%s || ' days')::INTERVAL
                      OR next_due_date = CURRENT_DATE
                      OR (
                          next_due_date < CURRENT_DATE
                          AND (last_reminder_sent_at IS NULL OR last_reminder_sent_at <= NOW() - (%s || ' days')::INTERVAL)
                      )
                  )
                ORDER BY next_due_date ASC
                """,
                (before_days, before_days, overdue_interval_days),
            )
            return [_serialize_student(r) for r in cur.fetchall()]
