"""
Downstream processor for verified GenieCampus webhook events (Revised PR #22 Contract).

Strictly read-only / downstream:
- Persists inbox record (geniecampus_webhook_inbox) with unique event_id and payload_hash.
- Rejects conflicting payloads reusing an existing event_id (ConflictingEventIdError -> 409).
- Preserves GenieCampus-issued IA numbers and unique payment_transaction_id values.
- Never infers payments from aggregate fee_paid changes or first-ever payment from ledger order.
- Never assumes admission confirmation from student.account_created or payment receipt alone.
- Never sends WhatsApp messages without authoritative consent (whatsapp_messaging_consent is True).
- Never generates GenieCampus passwords or activation links, and never writes back to GenieCampus.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

from api.db import get_db_conn
from api.security import mask_pii_payload, sanitize_text
from integrations.documind import DocuMindClient
from integrations.google_sheets import GoogleSheetsClient
from integrations.whatsapp import WhatsAppClient
from services.admission_service import (
    confirm_admission_and_first_payment,
    record_subsequent_installment,
)
from services.billing_queue_service import enqueue_failed_receipt
from services.enquiry_service import process_enquiry, update_enquiry_status


APPROVED_EVENT_TYPES = {
    "enquiry.created",
    "enquiry.updated",
    "enquiry.status_updated",
    "admission.confirmed",
    "student.account_created",
    "student.ia_number_assigned",
    "student.ia_number_updated",
    "student.account_activated",
    "payment.installment_received",
    "payment.full_payment_completed",
    "fee.due_date_updated",
    "fee.reminder_notification",
}


class ConflictingEventIdError(ValueError):
    """Raised when an existing event_id is reused with a different payload hash."""


def _parse_class_board(class_board: str) -> tuple[str, str]:
    raw = (class_board or "").strip()
    m = re.match(r"^(?:Class\s*)?([A-Za-z0-9]+)\s*[-/|]\s*(.+)$", raw, re.IGNORECASE)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return raw or "12", "CBSE"


def _sync_sheet_safe(tab: str, data: dict[str, Any], row_key: str) -> dict[str, Any]:
    try:
        return GoogleSheetsClient().append_row(tab, data, row_key=row_key)
    except Exception as exc:
        return {"ok": False, "tab": tab, "error": str(exc)}


async def process_geniecampus_webhook_event(
    payload: dict[str, Any],
    signature_verified: bool = True,
    raw_bytes: bytes | None = None,
    header_event_id: str | None = None,
) -> dict[str, Any]:
    event_id = sanitize_text(str(payload.get("event_id") or "")).strip()
    event_type = sanitize_text(str(payload.get("event_type") or "")).strip()
    occurred_at = payload.get("occurred_at")
    data = payload.get("data")

    if not event_id or not event_type or not isinstance(data, dict):
        raise ValueError("Webhook payload must include event_id, event_type, and data object")

    if header_event_id and header_event_id.strip() != event_id:
        raise ValueError("X-Intellekt-Event-Id header does not match payload event_id")

    if event_type not in APPROVED_EVENT_TYPES:
        raise ValueError(f"Unapproved event_type: {event_type}")

    payload_hash = hashlib.sha256(
        raw_bytes if raw_bytes is not None else json.dumps(payload, sort_keys=True).encode("utf-8")
    ).hexdigest()

    enquiry_obj = data.get("enquiry") if isinstance(data.get("enquiry"), dict) else {}
    ia_number = sanitize_text(str(data.get("ia_number") or data.get("student_id") or "")) or None
    payment_id = sanitize_text(str(data.get("payment_transaction_id") or data.get("payment_id") or "")) or None
    enquiry_id = sanitize_text(str(enquiry_obj.get("enq_id") or enquiry_obj.get("id") or data.get("enquiry_id") or "")) or None
    masked = mask_pii_payload(payload)

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT event_id, payload_hash, processing_state FROM geniecampus_webhook_inbox WHERE event_id = %s LIMIT 1",
                (event_id,),
            )
            inbox_row = cur.fetchone()
            if inbox_row:
                if inbox_row["payload_hash"] != payload_hash:
                    cur.execute(
                        "UPDATE geniecampus_webhook_inbox SET retry_count = retry_count + 1, last_error = 'Conflicting payload hash' WHERE event_id = %s",
                        (event_id,),
                    )
                    raise ConflictingEventIdError(f"Conflicting payload for existing event_id '{event_id}'")

                if inbox_row["processing_state"] == "processed":
                    cur.execute("SELECT downstream_summary FROM geniecampus_webhook_events WHERE event_id = %s LIMIT 1", (event_id,))
                    ev_row = cur.fetchone()
                    return {
                        "status": "duplicate_ignored",
                        "event_id": event_id,
                        "event_type": event_type,
                        "idempotent_replay": True,
                        "downstream_summary": (ev_row or {}).get("downstream_summary") or {},
                    }

            cur.execute(
                """
                INSERT INTO geniecampus_webhook_inbox (
                    event_id, payload_hash, event_type, occurred_at, signature_verified, processing_state, raw_payload_masked
                )
                VALUES (%s, %s, %s, %s, %s, 'queued', %s::jsonb)
                ON CONFLICT (event_id) DO UPDATE
                    SET retry_count = geniecampus_webhook_inbox.retry_count + 1,
                        processing_state = 'queued',
                        last_error = NULL
                """,
                (event_id, payload_hash, event_type, occurred_at, signature_verified, json.dumps(masked, default=str)),
            )
            cur.execute(
                """
                INSERT INTO geniecampus_webhook_events (
                    event_id, event_type, occurred_at, signature_verified, ia_number, payment_id, enquiry_id, processing_status, payload_masked
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'received', %s::jsonb)
                ON CONFLICT (event_id) DO UPDATE
                    SET signature_verified = EXCLUDED.signature_verified,
                        processing_status = 'received',
                        error_message = NULL
                """,
                (event_id, event_type, occurred_at, signature_verified, ia_number, payment_id, enquiry_id, json.dumps(masked, default=str)),
            )

    summary: dict[str, Any] = {"event_id": event_id, "event_type": event_type, "read_only_geniecampus": True}
    try:
        if event_type in ("enquiry.created", "enquiry.updated", "enquiry.status_updated"):
            summary.update({
                "status": "ignored_payment_first_workflow",
                "detail": "Pre-payment enquiry automation is disabled; workflow starts only after first confirmed payment.",
                "contact_sync": {"status": "disabled_payment_first_workflow"},
                "whatsapp": {"status": "disabled_per_simplified_workflow"},
            })

        elif event_type == "admission.confirmed":
            key_ref = ia_number or (f"ENQ-{enquiry_id}" if enquiry_id else event_id)
            class_grade, board = _parse_class_board(data.get("class_board", "Class 12 - CBSE"))
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO geniecampus_student_snapshots (
                            ia_number, student_name, parent_name, class_grade, board,
                            admission_status, last_event_id, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, 'Admitted', %s, NOW())
                        ON CONFLICT (ia_number) DO UPDATE
                            SET student_name = COALESCE(EXCLUDED.student_name, geniecampus_student_snapshots.student_name),
                                parent_name = COALESCE(EXCLUDED.parent_name, geniecampus_student_snapshots.parent_name),
                                admission_status = 'Admitted',
                                last_event_id = EXCLUDED.last_event_id,
                                updated_at = NOW()
                        """,
                        (key_ref, data.get("student_name"), data.get("parent_name"), class_grade, board, event_id),
                    )
            summary.update({"snapshot_key": key_ref, "admission_status": "Admitted"})

        elif event_type in ("student.account_created", "student.ia_number_assigned"):
            if not ia_number:
                raise ValueError(f"Missing student_id / ia_number in {event_type}")
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO geniecampus_student_snapshots (
                            ia_number, student_name, class_grade, board,
                            admission_status, activation_status, last_event_id, updated_at
                        )
                        VALUES (%s, %s, %s, %s, COALESCE((SELECT admission_status FROM geniecampus_student_snapshots WHERE ia_number = %s), 'pending_admission_confirmation'), 'pending', %s, NOW())
                        ON CONFLICT (ia_number) DO UPDATE
                            SET student_name = COALESCE(EXCLUDED.student_name, geniecampus_student_snapshots.student_name),
                                class_grade = COALESCE(NULLIF(EXCLUDED.class_grade, ''), geniecampus_student_snapshots.class_grade),
                                board = COALESCE(NULLIF(EXCLUDED.board, ''), geniecampus_student_snapshots.board),
                                last_event_id = EXCLUDED.last_event_id,
                                updated_at = NOW()
                        """,
                        (ia_number, data.get("student_name"), str(data.get("class") or ""), str(data.get("board") or ""), ia_number, event_id),
                    )
            summary.update({"ia_number": ia_number, "status": "snapshot_recorded_without_assuming_admission"})

        elif event_type == "student.ia_number_updated":
            prev_ia = sanitize_text(str(data.get("previous_student_id") or ""))
            if not ia_number:
                raise ValueError("Missing new student_id in student.ia_number_updated")
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    if prev_ia:
                        cur.execute("UPDATE students SET ia_number = %s, updated_at = NOW() WHERE ia_number = %s", (ia_number, prev_ia))
                        cur.execute("UPDATE geniecampus_student_snapshots SET ia_number = %s, last_event_id = %s, updated_at = NOW() WHERE ia_number = %s", (ia_number, event_id, prev_ia))
            summary.update({"previous_ia_number": prev_ia, "ia_number": ia_number, "status": "ia_number_updated"})

        elif event_type == "student.account_activated":
            if not ia_number:
                raise ValueError("Missing student_id in student.account_activated")
            acct_status = sanitize_text(str(data.get("account_status") or "active"))
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO geniecampus_student_snapshots (ia_number, student_name, activation_status, last_event_id, updated_at)
                        VALUES (%s, %s, %s, %s, NOW())
                        ON CONFLICT (ia_number) DO UPDATE
                            SET activation_status = EXCLUDED.activation_status,
                                last_event_id = EXCLUDED.last_event_id,
                                updated_at = NOW()
                        """,
                        (ia_number, data.get("student_name"), acct_status, event_id),
                    )
            summary.update({"ia_number": ia_number, "activation_status": acct_status})

        elif event_type == "fee.due_date_updated":
            if not ia_number:
                raise ValueError("Missing student_id / ia_number in fee.due_date_updated")
            new_due = data.get("next_due") or data.get("next_payment_due_date") or None
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE students SET next_due_date = %s, updated_at = NOW() WHERE ia_number = %s",
                        (new_due, ia_number),
                    )
            summary.update({"ia_number": ia_number, "next_due_date": new_due, "status": "due_date_synced"})

        elif event_type == "fee.reminder_notification":
            if not ia_number:
                raise ValueError("Missing student_id / ia_number in fee.reminder_notification")
            rem_status = sanitize_text(str(data.get("notification_status") or "Sent via GenieCampus App"))
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO geniecampus_reconciliation_state (entity_type, entity_key, sync_status, detail, last_synced_at)
                        VALUES ('fee_reminder', %s, %s, %s::jsonb, NOW())
                        ON CONFLICT (entity_type, entity_key) DO UPDATE
                            SET sync_status = EXCLUDED.sync_status, detail = EXCLUDED.detail, last_synced_at = NOW()
                        """,
                        (ia_number, rem_status, json.dumps({"event_id": event_id})),
                    )
            summary.update({"ia_number": ia_number, "reminder_status": rem_status, "whatsapp_fee_reminder": "disabled_handled_by_geniecampus"})

        elif event_type in ("payment.installment_received", "payment.full_payment_completed"):
            if not ia_number:
                raise ValueError("Missing GenieCampus ia_number / student_id in payment event")
            if not payment_id:
                raise ValueError("Missing unique payment_transaction_id in payment event; aggregate fee_paid inference is prohibited")

            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM students WHERE ia_number = %s LIMIT 1", (ia_number,))
                    existing_student = cur.fetchone()
                    cur.execute("SELECT * FROM geniecampus_payment_snapshots WHERE payment_id = %s LIMIT 1", (payment_id,))
                    existing_pay_snap = cur.fetchone()
                    cur.execute("SELECT admission_status FROM geniecampus_student_snapshots WHERE ia_number = %s LIMIT 1", (ia_number,))
                    snap_row = cur.fetchone()

            total_fee = float(data.get("total_agreed_fee") or data.get("agreed_fee") or 50000)
            paid_amt = float(data.get("current_payment_amount") or data.get("paid_amount") or data.get("amount") or 0)
            if paid_amt <= 0:
                raise ValueError("Payment amount must be greater than zero")

            # Do not assume admission confirmation solely from a payment event unless admission.confirmed
            # was recorded or admission_status == 'Admitted' is explicitly supplied.
            admission_confirmed = (
                str(data.get("admission_status") or "").strip().lower() == "admitted"
                or (snap_row is not None and str(snap_row.get("admission_status") or "").lower() == "admitted")
            )
            out_of_order_held = not admission_confirmed

            from services.payment_first_sync_service import is_historical_student
            if is_historical_student(ia_number):
                if existing_student:
                    new_paid_hist = float(existing_student["paid_amount"] or 0) + paid_amt
                    new_bal_hist = max(total_fee - new_paid_hist, 0.0)
                    pstat_hist = "Paid" if new_bal_hist <= 0 else "Partial"
                    with get_db_conn() as conn:
                        with conn.cursor() as cur:
                            cur.execute(
                                """
                                UPDATE students
                                SET agreed_fee = %s,
                                    paid_amount = %s,
                                    payment_status = %s,
                                    next_due_date = %s,
                                    is_historical = TRUE,
                                    updated_at = NOW()
                                WHERE ia_number = %s
                                """,
                                (total_fee, new_paid_hist, pstat_hist, data.get("next_payment_due_date"), ia_number),
                            )
                return {
                    "status": "blocked_historical_student",
                    "ia_number": ia_number,
                    "documind_receipt_no": None,
                    "whatsapp_invite_status": "skipped_historical_student",
                }

            if not existing_student:
                adm_res = confirm_admission_and_first_payment({
                    "ia_number": ia_number,
                    "student_name": data.get("student_name") or "Student",
                    "parent_name": data.get("parent_name") or "Parent",
                    "parent_phone": data.get("parent_mobile") or data.get("student_mobile") or "9000000000",
                    "student_phone": data.get("student_mobile"),
                    "class_grade": str(data.get("class") or "12"),
                    "board": str(data.get("board") or "CBSE"),
                    "subjects": data.get("subjects") or [],
                    "agreed_fee": total_fee,
                    "paid_amount": paid_amt,
                    "total_terms": max(int(data.get("installment_number") or 1), 3),
                    "next_due_date": data.get("next_payment_due_date"),
                    "transaction_ref": payment_id,
                    "idempotency_key": payment_id,
                    "admission_status": "Converted",
                    "payment_verified": True,
                    "whatsapp_consent": data.get("whatsapp_messaging_consent") is True,
                })
                student_row = adm_res["student"]
                idempotent_pay = adm_res["idempotent_replay"]
            else:
                inst_res = record_subsequent_installment({
                    "ia_number": ia_number,
                    "amount": paid_amt,
                    "transaction_ref": payment_id,
                    "payment_method": data.get("payment_method") or "UPI",
                    "next_due_date": data.get("next_payment_due_date"),
                    "payment_verified": True,
                })
                student_row = inst_res["student"]
                idempotent_pay = inst_res["idempotent_replay"]

            balance_val = float(
                student_row["balance_fee"]
                if student_row.get("balance_fee") is not None
                else max(float(student_row["agreed_fee"]) - float(student_row["paid_amount"]), 0.0)
            )
            inst_no = int(data.get("installment_number") or 1)

            # Single DocuMind AI receipt per unique payment_transaction_id
            dm_res: dict[str, Any] = {}
            if existing_pay_snap and existing_pay_snap.get("documind_receipt_no"):
                dm_res = {
                    "receipt_number": existing_pay_snap["documind_receipt_no"],
                    "document_id": existing_pay_snap["documind_document_id"],
                    "duplicate": True,
                }
            elif not idempotent_pay:
                try:
                    dm_res = await DocuMindClient().create_receipt({
                        "ia_number": ia_number,
                        "student_name": student_row["student_name"],
                        "customer_name": student_row["parent_name"],
                        "parent_phone": student_row["parent_phone"],
                        "class_board": f"Class {student_row['class_grade']} - {student_row['board']}",
                        "agreed_fee": float(student_row["agreed_fee"]),
                        "amount_paid": paid_amt,
                        "total_paid_amount": float(student_row["paid_amount"]),
                        "balance_fee": balance_val,
                        "installment_number": inst_no,
                        "transaction_ref": payment_id,
                        "payment_method": data.get("payment_method") or "UPI",
                        "payment_date": datetime.now(timezone.utc).date().isoformat(),
                        "next_due_date": data.get("next_payment_due_date"),
                    })
                except Exception as dm_exc:
                    bq_id = enqueue_failed_receipt(
                        ia_number=ia_number,
                        customer_name=student_row["parent_name"],
                        customer_phone=student_row["parent_phone"],
                        amount_paid=paid_amt,
                        agreed_fee=float(student_row["agreed_fee"]),
                        balance_fee=balance_val,
                        total_terms=int(student_row.get("total_terms") or 3),
                        transaction_ref=payment_id,
                        installment_number=inst_no,
                        error=dm_exc,
                    )
                    dm_res = {"status": "queued_billing_fallback", "billing_queue_id": bq_id, "error": str(dm_exc)}

            receipt_no = dm_res.get("receipt_number") or dm_res.get("receipt_no") or dm_res.get("invoice_number") or ""
            doc_id = dm_res.get("document_id") or ""
            pdf_url = dm_res.get("receipt_pdf_url") or dm_res.get("invoice_pdf_url") or ""

            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO geniecampus_student_snapshots (
                            ia_number, student_name, parent_name, class_grade, board,
                            admission_status, total_agreed_fee, paid_amount, balance_amount, last_event_id, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                        ON CONFLICT (ia_number) DO UPDATE
                            SET paid_amount = EXCLUDED.paid_amount,
                                balance_amount = EXCLUDED.balance_amount,
                                admission_status = COALESCE(geniecampus_student_snapshots.admission_status, EXCLUDED.admission_status),
                                last_event_id = EXCLUDED.last_event_id,
                                updated_at = NOW()
                        """,
                        (
                            ia_number, student_row["student_name"], student_row["parent_name"],
                            student_row["class_grade"], student_row["board"],
                            "Admitted" if admission_confirmed else "Pending Admission Confirmation",
                            float(student_row["agreed_fee"]), float(student_row["paid_amount"]), balance_val, event_id,
                        ),
                    )
                    cur.execute(
                        """
                        INSERT INTO geniecampus_payment_snapshots (
                            payment_id, ia_number, amount, installment_number, payment_method,
                            documind_receipt_no, documind_document_id, last_event_id
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (payment_id) DO NOTHING
                        """,
                        (payment_id, ia_number, paid_amt, inst_no, data.get("payment_method") or "UPI", receipt_no or None, doc_id or None, event_id),
                    )
                    cur.execute(
                        """
                        INSERT INTO geniecampus_reconciliation_state (entity_type, entity_key, sync_status, detail, last_synced_at)
                        VALUES ('student_payment', %s, 'synced', %s::jsonb, NOW())
                        ON CONFLICT (entity_type, entity_key) DO UPDATE
                            SET sync_status = 'synced', detail = EXCLUDED.detail, last_synced_at = NOW()
                        """,
                        (f"{ia_number}:{payment_id}", json.dumps({"event_id": event_id, "balance": balance_val})),
                    )

            sheets_master = _sync_sheet_safe(
                "Master_Admissions",
                {
                    "IA_Number": ia_number,
                    "Admission_Date": datetime.now(timezone.utc).date().isoformat(),
                    "Student_Name": student_row["student_name"],
                    "Parent_Name": student_row["parent_name"],
                    "Class_Grade": student_row["class_grade"],
                    "Board": student_row["board"],
                    "Subjects": ", ".join(data.get("subjects") or []),
                    "Parent_Phone": student_row["parent_phone"],
                    "Student_Phone": student_row.get("student_phone") or "",
                    "Agreed_Fee": float(student_row["agreed_fee"]),
                    "Paid_Amount": float(student_row["paid_amount"]),
                    "Balance_Fee": balance_val,
                    "Total_Terms": int(student_row.get("total_terms") or 3),
                    "Next_Due_Date": data.get("next_payment_due_date") or "",
                    "DocuMind_Receipt_No": receipt_no,
                    "DocuMind_Document_ID": doc_id,
                    "Payment_Status": "Paid" if balance_val <= 0 else "Partial",
                    "Admission_Status": "Admitted" if admission_confirmed else "Pending",
                    "Onboarding_Status": "Held (Awaiting Admission)" if out_of_order_held else "Awaiting Consent",
                    "Last_Updated": datetime.now(timezone.utc).isoformat(),
                },
                row_key=ia_number,
            )
            sheets_pay = _sync_sheet_safe(
                "Payment_History",
                {
                    "Transaction_Reference": payment_id,
                    "IA_Number": ia_number,
                    "Student_Name": student_row["student_name"],
                    "Installment_Number": inst_no,
                    "Payment_Date": datetime.now(timezone.utc).date().isoformat(),
                    "Payment_Method": data.get("payment_method") or "UPI",
                    "Amount_Paid": paid_amt,
                    "Total_Paid": float(student_row["paid_amount"]),
                    "Balance_Fee": balance_val,
                    "DocuMind_Receipt_No": receipt_no,
                    "DocuMind_Document_ID": doc_id,
                    "Payment_Status": "Paid" if balance_val <= 0 else "Partial",
                },
                row_key=payment_id,
            )

            consent_granted = data.get("whatsapp_messaging_consent") is True
            group_key = f"{student_row['class_grade']}:{student_row['board']}"
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT status, wamid FROM whatsapp_group_invite_log WHERE ia_number = %s AND group_key = %s LIMIT 1",
                        (ia_number, group_key),
                    )
                    existing_invite = cur.fetchone()
                    from services.group_directory_service import find_matching_group
                    grp_row = find_matching_group(
                        cur,
                        board=student_row["board"],
                        class_grade=student_row["class_grade"],
                        subjects=student_row.get("subjects"),
                        academic_year=student_row.get("academic_year"),
                    )

            from services.payment_first_sync_service import is_historical_student
            if is_historical_student(ia_number):
                wa_res = {"status": "skipped", "reason": "blocked_historical_student"}
            elif existing_invite and existing_invite["status"] == "sent":
                wa_res = {"status": "skipped_already_invited", "group_key": group_key}
            elif out_of_order_held:
                wa_res = {"status": "held_awaiting_admission_confirmation"}
            elif not consent_granted:
                wa_res = {"status": "skipped_no_authoritative_consent"}
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO whatsapp_group_invite_log (ia_number, group_key, status, reason) VALUES (%s, %s, 'skipped', 'missing_consent') ON CONFLICT (ia_number, group_key) DO NOTHING",
                            (ia_number, group_key),
                        )
            elif not grp_row or not grp_row.get("group_invite_link"):
                wa_res = {"status": "skipped_missing_group_link", "group_key": group_key}
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO whatsapp_group_invite_log (ia_number, group_key, status, reason) VALUES (%s, %s, 'skipped', 'missing_group_link') ON CONFLICT (ia_number, group_key) DO NOTHING",
                            (ia_number, group_key),
                        )
            else:
                wa_res = await WhatsAppClient().send_template_message(
                    to_phone=student_row["parent_phone"],
                    template_name="class_group_invitation",
                    body_params=[
                        student_row["parent_name"],
                        f"Class {student_row['class_grade']} {student_row['board']}",
                        student_row["student_name"],
                        ia_number,
                        grp_row["group_invite_link"],
                    ],
                    consent_granted=True,
                    ia_number=ia_number,
                    idempotency_key=f"group-invite:{ia_number}:{group_key}",
                )
                inv_status = "sent" if wa_res.get("status") in ("sent", "api_accepted") else wa_res.get("status", "skipped")
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO whatsapp_group_invite_log (ia_number, group_key, status, reason, wamid)
                            VALUES (%s, %s, %s, %s, %s)
                            ON CONFLICT (ia_number, group_key) DO UPDATE
                                SET status = EXCLUDED.status, wamid = COALESCE(EXCLUDED.wamid, whatsapp_group_invite_log.wamid)
                            """,
                            (ia_number, group_key, inv_status, None if inv_status == "sent" else inv_status, wa_res.get("message_id")),
                        )

            summary.update({
                "ia_number": ia_number,
                "payment_id": payment_id,
                "balance_amount": balance_val,
                "idempotent_payment_replay": idempotent_pay,
                "out_of_order_held": out_of_order_held,
                "documind": dm_res,
                "sheets_master": sheets_master,
                "sheets_payment": sheets_pay,
                "whatsapp": wa_res,
            })

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE geniecampus_webhook_inbox SET processing_state = 'processed', processed_at = NOW() WHERE event_id = %s", (event_id,))
                cur.execute(
                    "UPDATE geniecampus_webhook_events SET processing_status = 'processed', downstream_summary = %s::jsonb, processed_at = NOW() WHERE event_id = %s",
                    (json.dumps(summary, default=str), event_id),
                )
        return {"status": "processed", "idempotent_replay": False, **summary}

    except Exception as exc:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE geniecampus_webhook_inbox SET processing_state = 'failed', last_error = %s WHERE event_id = %s", (str(exc), event_id))
                cur.execute(
                    "UPDATE geniecampus_webhook_events SET processing_status = 'failed', error_message = %s, downstream_summary = %s::jsonb WHERE event_id = %s",
                    (str(exc), json.dumps(summary, default=str), event_id),
                )
        raise
