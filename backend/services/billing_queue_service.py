"""
Persistent Billing Queue & Recovery Service for DocuMind AI receipts.
- Preserves payment records even when DocuMind AI is unavailable.
- Pauses automatic retries on 401/403 invalid API credentials.
- Schedules exponential backoff for transient errors.
- Prevents duplicate receipts via transaction_ref / Idempotency-Key.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx

from api.db import get_db_conn
from api.security import mask_phone, sanitize_text
from integrations.documind import DocuMindClient
from integrations.google_sheets import GoogleSheetsClient


def _classify_error(exc: Exception) -> tuple[str, Optional[datetime], Optional[str]]:
    if isinstance(exc, httpx.HTTPStatusError):
        if exc.response.status_code in (401, 403):
            return (
                "Paused (Invalid Credentials)",
                None,
                f"HTTP {exc.response.status_code}: DocuMind API credentials invalid or revoked",
            )
        if exc.response.status_code in (400, 404, 422):
            return (
                "Requires Manual Correction",
                None,
                f"HTTP {exc.response.status_code}: Permanent validation error — manual correction required",
            )
    next_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    return ("Pending Retry", next_at, None)


def enqueue_failed_receipt(
    *,
    ia_number: str,
    customer_name: str,
    customer_phone: str,
    amount_paid: float,
    agreed_fee: float,
    balance_fee: float,
    total_terms: int,
    transaction_ref: str,
    installment_number: int = 1,
    payment_id: Optional[str] = None,
    error: Exception | str = "DocuMind unavailable",
) -> str | None:
    if isinstance(error, Exception):
        status_label, next_retry_at, paused_reason = _classify_error(error)
        err_msg = str(error)[:500]
    else:
        status_label, next_retry_at, paused_reason = ("Pending Retry", datetime.now(timezone.utc) + timedelta(minutes=5), None)
        err_msg = str(error)[:500]

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO billing_queue (
                    student_id, payment_id, ia_number, customer_name, customer_phone,
                    amount_paid, agreed_fee, balance_fee, total_terms,
                    transaction_ref, installment_number, status, retry_count,
                    last_error, next_retry_at, paused_reason
                )
                SELECT id, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s, %s, %s
                FROM students WHERE ia_number = %s
                ON CONFLICT (transaction_ref) WHERE transaction_ref IS NOT NULL DO UPDATE
                    SET status = EXCLUDED.status,
                        retry_count = billing_queue.retry_count + 1,
                        last_error = EXCLUDED.last_error,
                        next_retry_at = EXCLUDED.next_retry_at,
                        paused_reason = EXCLUDED.paused_reason
                RETURNING id
                """,
                (
                    payment_id,
                    ia_number,
                    sanitize_text(customer_name),
                    mask_phone(customer_phone),
                    amount_paid,
                    agreed_fee,
                    balance_fee,
                    total_terms,
                    transaction_ref,
                    installment_number,
                    status_label,
                    err_msg,
                    next_retry_at,
                    paused_reason,
                    ia_number,
                ),
            )
            row = cur.fetchone()
            return str(row["id"]) if row else None


async def retry_billing_queue_item(queue_id: str) -> dict[str, Any]:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT bq.*, s.student_name, s.class_grade, s.board, s.paid_amount AS total_paid_amount
                FROM billing_queue bq
                JOIN students s ON s.id = bq.student_id
                WHERE bq.id = %s
                LIMIT 1
                """,
                (queue_id,),
            )
            item = cur.fetchone()
            if not item:
                raise LookupError("Billing queue item not found")

            if item["status"] == "Completed" and item.get("documind_receipt_no"):
                return {
                    "status": "already_completed",
                    "queue_id": queue_id,
                    "receipt_number": item["documind_receipt_no"],
                    "document_id": item.get("documind_document_id"),
                }

            tx_ref = item.get("transaction_ref") or f"BQ-{queue_id}"
            cur.execute(
                "SELECT documind_receipt_no, documind_document_id, receipt_pdf_url FROM payments WHERE transaction_ref = %s LIMIT 1",
                (tx_ref,),
            )
            existing_pay = cur.fetchone()
            if existing_pay and existing_pay.get("documind_receipt_no"):
                cur.execute(
                    """
                    UPDATE billing_queue
                    SET status = 'Completed',
                        documind_receipt_no = %s,
                        documind_document_id = %s,
                        invoice_number = %s,
                        invoice_pdf_url = %s,
                        last_error = NULL,
                        paused_reason = NULL,
                        next_retry_at = NULL,
                        completed_at = NOW()
                    WHERE id = %s
                    """,
                    (
                        existing_pay["documind_receipt_no"],
                        existing_pay.get("documind_document_id"),
                        existing_pay["documind_receipt_no"],
                        existing_pay.get("receipt_pdf_url"),
                        queue_id,
                    ),
                )
                return {
                    "status": "recovered_existing_receipt",
                    "queue_id": queue_id,
                    "receipt_number": existing_pay["documind_receipt_no"],
                    "document_id": existing_pay.get("documind_document_id"),
                }

    dm = DocuMindClient()
    try:
        resp = await dm.create_receipt({
            "ia_number": item["ia_number"],
            "student_name": item["student_name"],
            "customer_name": item["customer_name"],
            "class_board": f"Class {item['class_grade']} - {item['board']}",
            "agreed_fee": float(item["agreed_fee"]),
            "amount_paid": float(item["amount_paid"]),
            "total_paid_amount": max(float(item["agreed_fee"]) - float(item["balance_fee"]), float(item["amount_paid"])),
            "balance_fee": float(item["balance_fee"]),
            "installment_number": int(item.get("installment_number") or 1),
            "transaction_ref": tx_ref,
            "payment_method": "UPI",
            "payment_date": datetime.now(timezone.utc).date().isoformat(),
        })
    except Exception as exc:
        status_label, next_at, paused_reason = _classify_error(exc)
        backoff_mins = 5 * (2 ** min(int(item.get("retry_count") or 0), 4))
        if status_label == "Pending Retry":
            next_at = datetime.now(timezone.utc) + timedelta(minutes=backoff_mins)
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE billing_queue
                    SET status = %s,
                        retry_count = retry_count + 1,
                        last_error = %s,
                        next_retry_at = %s,
                        paused_reason = %s
                    WHERE id = %s
                    """,
                    (status_label, str(exc)[:500], next_at, paused_reason, queue_id),
                )
        return {"status": "retry_failed", "queue_status": status_label, "error": str(exc)[:300]}

    rec_no = resp.get("receipt_number") or ""
    doc_id = resp.get("document_id") or ""
    pdf_url = resp.get("receipt_pdf_url") or ""

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE billing_queue
                SET status = 'Completed',
                    documind_receipt_no = %s,
                    documind_document_id = %s,
                    invoice_number = %s,
                    invoice_pdf_url = %s,
                    last_error = NULL,
                    paused_reason = NULL,
                    next_retry_at = NULL,
                    completed_at = NOW()
                WHERE id = %s
                """,
                (rec_no, doc_id, rec_no, pdf_url, queue_id),
            )
            cur.execute(
                "UPDATE students SET documind_document_id = %s, documind_receipt_no = %s, receipt_pdf_url = %s, updated_at = NOW() WHERE ia_number = %s",
                (doc_id, rec_no, pdf_url, item["ia_number"]),
            )
            cur.execute(
                "UPDATE payments SET documind_document_id = %s, documind_receipt_no = %s, receipt_pdf_url = %s WHERE transaction_ref = %s",
                (doc_id, rec_no, pdf_url, tx_ref),
            )

    try:
        GoogleSheetsClient().append_row(
            "Payment_History",
            {
                "Transaction_Reference": tx_ref,
                "IA_Number": item["ia_number"],
                "Student_Name": item["student_name"],
                "Amount_Paid": float(item["amount_paid"]),
                "DocuMind_Receipt_No": rec_no,
                "DocuMind_Document_ID": doc_id,
                "Payment_Date": datetime.now(timezone.utc).date().isoformat(),
            },
            row_key=tx_ref,
        )
    except Exception:
        pass

    try:
        from services.payment_first_sync_service import resume_post_receipt_onboarding
        await resume_post_receipt_onboarding(tx_ref, doc_id=doc_id, receipt_no=rec_no)
    except Exception:
        pass

    return {
        "status": "recovered",
        "queue_id": queue_id,
        "ia_number": item["ia_number"],
        "receipt_number": rec_no,
        "document_id": doc_id,
        "receipt_pdf_url": pdf_url,
    }


async def retry_due_billing_items() -> dict[str, Any]:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id FROM billing_queue
                WHERE status = 'Pending Retry'
                  AND (next_retry_at IS NULL OR next_retry_at <= NOW())
                ORDER BY created_at ASC
                LIMIT 20
                """
            )
            rows = cur.fetchall()
    results = []
    for r in rows:
        results.append(await retry_billing_queue_item(str(r["id"])))
    return {"processed": len(results), "results": results}
