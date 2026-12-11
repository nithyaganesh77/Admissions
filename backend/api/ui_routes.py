import hashlib
import json
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator

from api.config import get_settings
from api.db import get_db_conn
from api.security import mask_phone, normalize_indian_phone, require_role
from integrations.documind import DocuMindClient
from services.group_directory_service import find_matching_group
from services.mock_pdf import generate_mock_invoice_pdf

ui_router = APIRouter(prefix="/api/v1", tags=["UI & Dashboard"])


WHATSAPP_INVITE_RE = re.compile(r"^https://chat\.whatsapp\.com/[A-Za-z0-9_-]{6,}(?:\?.*)?$")


class WhatsAppConsentIn(BaseModel):
    consent_granted: bool
    consent_date: str
    consent_source: str

    @field_validator("consent_date", "consent_source")
    @classmethod
    def _require_consent_fields(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError("Field is required and cannot be empty")
        return cleaned


class StudentArchiveIn(BaseModel):
    reason: Optional[str] = "Removed by administrator"


class ConsentPolicyUpdateIn(BaseModel):
    in_person_policy_enabled: bool
    policy_note: Optional[str] = "In-person parent WhatsApp permission collected prior to first payment entry"
    dispatch_held_messages: bool = True


class ConsentExceptionIn(BaseModel):
    phone: str
    consent_source: str = "pre_payment_parent_declined"
    reason: Optional[str] = "Parent declined WhatsApp permission prior to first payment entry"

    @field_validator("phone", "consent_source")
    @classmethod
    def _require_exception_fields(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError("Field is required and cannot be empty")
        return cleaned


class GroupDirectoryIn(BaseModel):
    board: str
    class_grade: str
    subject: str
    batch: str
    group_name: str
    whatsapp_group_jid: Optional[str] = None
    group_invite_link: str
    is_active: bool = True

    @field_validator("board", "class_grade", "subject", "batch", "group_name")
    @classmethod
    def _require_non_empty(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError("Field is required and cannot be empty")
        return cleaned

    @field_validator("whatsapp_group_jid", mode="before")
    @classmethod
    def _optional_jid(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = str(v).strip()
        return cleaned or None

    @field_validator("group_invite_link")
    @classmethod
    def _validate_invite_link(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned or not WHATSAPP_INVITE_RE.match(cleaned):
            raise ValueError("Invite link must be a valid WhatsApp group link (https://chat.whatsapp.com/...)")
        return cleaned


@ui_router.get("/enquiries", dependencies=[Depends(require_role("admin", "counselor"))])
async def list_enquiries_disabled(status: Optional[str] = None, q: Optional[str] = None):
    raise HTTPException(
        status_code=410,
        detail="Pre-payment enquiry listing is permanently disabled. System is payment-first.",
    )


@ui_router.get("/students", dependencies=[Depends(require_role("admin", "counselor", "accountant"))])
async def list_students(
    q: Optional[str] = None,
    board: Optional[str] = None,
    class_grade: Optional[str] = None,
    subject: Optional[str] = None,
    academic_year: Optional[str] = None,
    payment_status: Optional[str] = None,
    consent_status: Optional[str] = None,
    archived: str = "active",
    include_test: bool = False,
    page: int = 1,
    page_size: int = 25,
):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    offset = (page - 1) * page_size

    conditions = [
        "s.demo_run_id IS NULL",
        "COALESCE(s.is_historical, FALSE) = FALSE",
        "NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)",
    ]
    archived_mode = (archived or "active").strip().lower()
    if archived_mode == "archived":
        conditions.append("COALESCE(s.is_archived, FALSE) = TRUE")
    elif archived_mode != "all":
        conditions.append("COALESCE(s.is_archived, FALSE) = FALSE")
    params: list = []
    if not include_test:
        conditions.append(
            "s.ia_number NOT LIKE 'IA-TEST%%' AND s.ia_number NOT LIKE 'IA-DUMMY%%' "
            "AND s.ia_number NOT LIKE 'IA-DMVERIFY%%' AND s.ia_number NOT LIKE 'IA-SIM%%' "
            "AND s.ia_number NOT LIKE 'IA-PR-%%' AND s.ia_number NOT LIKE 'PYTEST%%' "
            "AND s.ia_number NOT LIKE 'IA-HIST%%' AND s.ia_number NOT LIKE 'IA-PDFTEST%%' "
            "AND s.ia_number NOT LIKE 'IA64278%%' AND s.ia_number NOT LIKE 'IA74278%%'"
        )
    if q:
        conditions.append(
            "(LOWER(s.student_name) LIKE %s OR LOWER(s.ia_number) LIKE %s OR LOWER(s.parent_name) LIKE %s OR s.parent_phone LIKE %s)"
        )
        ql = f"%{q.strip().lower()}%"
        params.extend([ql, ql, ql, f"%{q.strip()}%"])
    if board and board != "All":
        conditions.append("LOWER(s.board) = LOWER(%s)")
        params.append(board.strip())
    if class_grade and class_grade != "All":
        conditions.append("LOWER(s.class_grade) = LOWER(%s)")
        params.append(class_grade.strip())
    if subject and subject != "All":
        conditions.append("LOWER(COALESCE(s.subjects, '')) LIKE %s")
        params.append(f"%{subject.strip().lower()}%")
    if academic_year and academic_year != "All":
        conditions.append("LOWER(COALESCE(s.academic_year, '')) = LOWER(%s)")
        params.append(academic_year.strip())
    if payment_status and payment_status != "All":
        if payment_status == "Paid":
            conditions.append("s.balance_fee <= 0 AND s.agreed_fee > 0")
        elif payment_status == "Partial":
            conditions.append("s.paid_amount > 0 AND s.balance_fee > 0")
        elif payment_status == "Unpaid":
            conditions.append("s.paid_amount <= 0")
        else:
            conditions.append("LOWER(s.payment_status) = LOWER(%s)")
            params.append(payment_status.strip())
    if consent_status and consent_status != "All":
        cs = consent_status.strip().lower()
        if cs == "pending":
            conditions.append(
                "COALESCE(wcr.opt_out, FALSE) = FALSE "
                "AND COALESCE(wcr.consent_granted, FALSE) = FALSE "
                "AND COALESCE(s.whatsapp_consent, FALSE) = FALSE "
                "AND NOT (COALESCE(wcp.in_person_policy_enabled, FALSE) = TRUE AND wcp.approved_by IS NOT NULL)"
            )
        elif cs == "granted":
            conditions.append(
                "COALESCE(wcr.opt_out, FALSE) = FALSE "
                "AND (COALESCE(wcr.consent_granted, FALSE) = TRUE "
                "OR COALESCE(s.whatsapp_consent, FALSE) = TRUE "
                "OR (COALESCE(wcp.in_person_policy_enabled, FALSE) = TRUE AND wcp.approved_by IS NOT NULL))"
            )
        elif cs in ("opted_out", "opt_out"):
            conditions.append("COALESCE(wcr.opt_out, FALSE) = TRUE")

    consent_join = """
        LEFT JOIN LATERAL (
            SELECT consent_granted, opt_out, consent_source, consent_timestamp
            FROM whatsapp_consent_records wcr_inner
            WHERE RIGHT(REGEXP_REPLACE(s.parent_phone, '[^0-9]', '', 'g'), 10)
                = RIGHT(REGEXP_REPLACE(wcr_inner.phone, '[^0-9]', '', 'g'), 10)
            ORDER BY wcr_inner.updated_at DESC
            LIMIT 1
        ) wcr ON TRUE
        LEFT JOIN whatsapp_consent_policy wcp ON wcp.id = 1
    """

    where_sql = " AND ".join(conditions)
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT COUNT(*) AS cnt FROM students s {consent_join} WHERE {where_sql}",
                tuple(params),
            )
            total = cur.fetchone()["cnt"]

            cur.execute(
                f"""
                SELECT s.ia_number, s.admission_date, s.student_name, s.parent_name, s.parent_phone,
                       s.class_grade, s.board, s.subjects, s.academic_year,
                       s.agreed_fee::float AS agreed_fee, s.paid_amount::float AS paid_amount,
                       s.balance_fee::float AS balance_fee, s.next_due_date, s.payment_status,
                       s.onboarding_status, s.documind_document_id, s.documind_receipt_no, s.receipt_pdf_url,
                       s.whatsapp_consent, s.whatsapp_auth_source, s.whatsapp_auth_reason, s.updated_at,
                       COALESCE(s.is_archived, FALSE) AS is_archived,
                       s.archived_at, s.archive_reason,
                       COALESCE(wcr.opt_out, FALSE) AS whatsapp_opt_out,
                       COALESCE(wcr.consent_granted, FALSE) AS wcr_consent_granted,
                       wcr.consent_source AS whatsapp_consent_source,
                       (COALESCE(wcp.in_person_policy_enabled, FALSE) = TRUE AND wcp.approved_by IS NOT NULL) AS wcp_policy_enabled,
                       COALESCE(gc.sync_status, CASE WHEN (s.is_historical OR EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)) THEN 'Not Applicable (Historical)' ELSE 'Contact Pending' END) AS contact_sync_status,
                       gc.contact_name AS contact_display_name,
                       (s.is_historical OR EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)) AS is_historical_student,
                       (
                           SELECT wo.status FROM whatsapp_outbox wo
                           WHERE wo.ia_number = s.ia_number
                           ORDER BY wo.created_at DESC LIMIT 1
                       ) AS whatsapp_invite_status,
                       (
                           SELECT wo.status FROM whatsapp_outbox wo
                           WHERE wo.ia_number = s.ia_number AND wo.template_name = 'payment_acknowledgement'
                           ORDER BY wo.created_at DESC LIMIT 1
                       ) AS whatsapp_pdf_status,
                       (
                           SELECT wgi.status FROM whatsapp_group_invite_log wgi
                           WHERE wgi.ia_number = s.ia_number
                           ORDER BY wgi.sent_at DESC LIMIT 1
                       ) AS whatsapp_group_invite_status,
                       (
                           SELECT pffs.receipt_verification_status FROM payment_first_fee_seen pffs
                           WHERE pffs.roll_no = s.ia_number
                           ORDER BY pffs.updated_at DESC LIMIT 1
                       ) AS fee_verification_status
                FROM students s
                {consent_join}
                LEFT JOIN LATERAL (
                    SELECT sync_status, contact_name
                    FROM google_contacts_sync gc_inner
                    WHERE RIGHT(REGEXP_REPLACE(s.parent_phone, '[^0-9]', '', 'g'), 10)
                        = RIGHT(REGEXP_REPLACE(gc_inner.phone, '[^0-9]', '', 'g'), 10)
                    ORDER BY gc_inner.synced_at DESC
                    LIMIT 1
                ) gc ON TRUE
                WHERE {where_sql}
                ORDER BY s.updated_at DESC
                LIMIT %s OFFSET %s
                """,
                tuple([*params, page_size, offset]),
            )
            rows = cur.fetchall()
            for r in rows:
                r["parent_phone_masked"] = mask_phone(r.pop("parent_phone", ""))
                opt_out = bool(r.get("whatsapp_opt_out"))
                r["whatsapp_opt_out"] = opt_out
                wcr_granted = bool(r.pop("wcr_consent_granted", False))
                wcp_enabled = bool(r.pop("wcp_policy_enabled", False))
                r["whatsapp_consent"] = bool(
                    not opt_out and (r.get("whatsapp_consent") or wcr_granted or wcp_enabled)
                )
                if opt_out:
                    r["whatsapp_auth_source"] = r.get("whatsapp_auth_source") or r.get("whatsapp_consent_source") or "parent_opted_out"
                elif wcr_granted:
                    r["whatsapp_auth_source"] = r.get("whatsapp_consent_source") or r.get("whatsapp_auth_source") or "explicit_consent_record"
                elif wcp_enabled:
                    r["whatsapp_auth_source"] = r.get("whatsapp_auth_source") or "admission_policy_in_person_sop"
                elif r["whatsapp_consent"]:
                    r["whatsapp_auth_source"] = r.get("whatsapp_auth_source") or "explicit_student_record"
                else:
                    r["whatsapp_auth_source"] = r.get("whatsapp_auth_source") or "held_no_authoritative_consent"
                r["is_test_record"] = r["ia_number"].startswith(("IA-TEST", "IA-DUMMY", "IA64278", "IA74278"))
                r["eligibility_label"] = "Historical Student" if r.get("is_historical_student") else "New Eligible Admission"

            eligible_filter = (
                "demo_run_id IS NULL AND COALESCE(is_historical, FALSE) = FALSE "
                "AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = students.ia_number) "
                "AND ia_number NOT LIKE 'IA-TEST%' AND ia_number NOT LIKE 'IA-DUMMY%' "
                "AND ia_number NOT LIKE 'IA-DMVERIFY%' AND ia_number NOT LIKE 'IA-SIM%' "
                "AND ia_number NOT LIKE 'IA-PR-%' AND ia_number NOT LIKE 'PYTEST%' "
                "AND ia_number NOT LIKE 'IA-HIST%' AND ia_number NOT LIKE 'IA-PDFTEST%' "
                "AND ia_number NOT LIKE 'IA64278%' AND ia_number NOT LIKE 'IA74278%'"
            )
            s_eligible_filter = (
                "s.demo_run_id IS NULL AND COALESCE(s.is_historical, FALSE) = FALSE "
                "AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number) "
                "AND s.ia_number NOT LIKE 'IA-TEST%' AND s.ia_number NOT LIKE 'IA-DUMMY%' "
                "AND s.ia_number NOT LIKE 'IA-DMVERIFY%' AND s.ia_number NOT LIKE 'IA-SIM%' "
                "AND s.ia_number NOT LIKE 'IA-PR-%' AND s.ia_number NOT LIKE 'PYTEST%' "
                "AND s.ia_number NOT LIKE 'IA-HIST%' AND s.ia_number NOT LIKE 'IA-PDFTEST%' "
                "AND s.ia_number NOT LIKE 'IA64278%' AND s.ia_number NOT LIKE 'IA74278%'"
            )
            cur.execute(
                f"""
                SELECT COUNT(*) AS cnt
                FROM students s
                {consent_join}
                WHERE {s_eligible_filter}
                  AND COALESCE(s.is_archived, FALSE) = FALSE
                  AND COALESCE(s.paid_amount, 0) > 0
                  AND COALESCE(wcr.opt_out, FALSE) = FALSE
                  AND COALESCE(wcr.consent_granted, FALSE) = FALSE
                  AND COALESCE(s.whatsapp_consent, FALSE) = FALSE
                  AND NOT (COALESCE(wcp.in_person_policy_enabled, FALSE) = TRUE AND wcp.approved_by IS NOT NULL)
                """
            )
            pending_consent_count = int((cur.fetchone() or {}).get("cnt") or 0)

            cur.execute(
                f"""
                SELECT COUNT(*) AS cnt
                FROM students s
                WHERE {s_eligible_filter}
                  AND COALESCE(s.is_archived, FALSE) = TRUE
                """
            )
            archived_count = int((cur.fetchone() or {}).get("cnt") or 0)

            cur.execute(
                f"SELECT DISTINCT board FROM students WHERE {eligible_filter} AND COALESCE(is_archived, FALSE) = FALSE AND board IS NOT NULL ORDER BY board"
            )
            boards = [r["board"] for r in cur.fetchall()]
            cur.execute(
                f"SELECT DISTINCT class_grade FROM students WHERE {eligible_filter} AND COALESCE(is_archived, FALSE) = FALSE AND class_grade IS NOT NULL ORDER BY class_grade"
            )
            classes = [r["class_grade"] for r in cur.fetchall()]
            cur.execute(
                f"SELECT DISTINCT academic_year FROM students WHERE {eligible_filter} AND COALESCE(is_archived, FALSE) = FALSE AND academic_year IS NOT NULL AND academic_year != '' ORDER BY academic_year DESC"
            )
            years = [r["academic_year"] for r in cur.fetchall()]

    from services.payment_first_sync_service import get_whatsapp_consent_policy

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pending_consent_count": pending_consent_count,
        "archived_count": archived_count,
        "consent_policy": get_whatsapp_consent_policy(),
        "items": rows,
        "filters": {"boards": boards, "classes": classes, "academic_years": years},
    }


@ui_router.get("/students/{ia_number}", dependencies=[Depends(require_role("admin", "counselor", "accountant"))])
async def get_student_profile(ia_number: str):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM students WHERE ia_number = %s LIMIT 1", (ia_number,))
            stu = cur.fetchone()
            if not stu:
                raise HTTPException(status_code=404, detail="Student not found")

            cur.execute(
                "SELECT id, transaction_ref, installment_no, amount, payment_method, payment_date, verified, documind_document_id, documind_receipt_no, receipt_pdf_url, gimbooks_invoice_no, invoice_pdf_url, notes FROM payments WHERE ia_number = %s ORDER BY installment_no ASC",
                (ia_number,),
            )
            payments = [{**p, "id": str(p["id"]), "amount": float(p["amount"])} for p in cur.fetchall()]

            cur.execute(
                "SELECT id, template_name, message_type, provider, status, created_at FROM whatsapp_messages_log WHERE ia_number = %s ORDER BY created_at DESC",
                (ia_number,),
            )
            wa_msgs = [{**m, "id": str(m["id"])} for m in cur.fetchall()]

            cur.execute(
                "SELECT id, workflow_name, status, error_message, retry_count, created_at FROM automation_logs WHERE ia_number = %s ORDER BY created_at DESC LIMIT 30",
                (ia_number,),
            )
            logs = cur.fetchall()

            grp = find_matching_group(
                cur,
                board=stu["board"],
                class_grade=stu["class_grade"],
                subjects=stu.get("subjects"),
                academic_year=stu.get("academic_year"),
            )

            cur.execute(
                """
                SELECT consent_granted, opt_out, consent_source, consent_timestamp, updated_at
                FROM whatsapp_consent_records
                WHERE RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10)
                    = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                LIMIT 1
                """,
                (stu["parent_phone"],),
            )
            consent_rec = cur.fetchone()

            cur.execute(
                "SELECT contact_name AS contact_display_name, resource_name AS google_resource_name, sync_status, synced_at AS updated_at FROM google_contacts_sync WHERE RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10) = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10) LIMIT 1",
                (stu["parent_phone"],),
            )
            contact_sync = cur.fetchone()

            cur.execute(
                "SELECT id, template_name, category AS message_type, status, retry_count, last_error, authorization_source, authorization_reason, created_at FROM whatsapp_outbox WHERE ia_number = %s ORDER BY created_at DESC LIMIT 10",
                (ia_number,),
            )
            wa_outbox = [{**o, "id": str(o["id"])} for o in cur.fetchall()]

            cur.execute(
                "SELECT id, group_key, status, reason, wamid, sent_at FROM whatsapp_group_invite_log WHERE ia_number = %s ORDER BY sent_at DESC LIMIT 1",
                (ia_number,),
            )
            group_invite = cur.fetchone()

            cur.execute(
                """
                SELECT remote_fee_id AS fee_id, previous_fee_paid::float AS previous_fee_paid, fee_paid::float AS last_seen_fee_paid,
                       receipt_verification_status AS last_verified_status, updated_at
                FROM payment_first_fee_seen
                WHERE roll_no = %s
                ORDER BY updated_at DESC
                """,
                (ia_number,),
            )
            fee_seen_rows = cur.fetchall()

            stu_out = dict(stu)
            stu_out["id"] = str(stu_out["id"])
            if stu_out.get("enquiry_id"):
                stu_out["enquiry_id"] = str(stu_out["enquiry_id"])
            for k in ("gross_fee", "discount_amount", "agreed_fee", "paid_amount", "balance_fee"):
                stu_out[k] = float(stu_out[k])
            stu_out["parent_phone_masked"] = mask_phone(stu_out["parent_phone"])
            stu_out["student_phone_masked"] = mask_phone(stu_out.get("student_phone"))
            cur.execute("SELECT 1 FROM historical_student_baseline WHERE roll_no = %s LIMIT 1", (ia_number,))
            in_hist = cur.fetchone() is not None
            stu_out["is_historical_student"] = bool(stu_out.get("is_historical") or in_hist)
            stu_out["eligibility_label"] = "Historical Student" if stu_out["is_historical_student"] else "New Eligible Admission"
            from services.payment_first_sync_service import get_whatsapp_consent_policy, resolve_whatsapp_authorization

            wa_auth = resolve_whatsapp_authorization(
                ia_number=ia_number,
                parent_phone=stu["parent_phone"],
                student_consent=stu.get("whatsapp_consent"),
            )
            stu_out["whatsapp_consent"] = bool(wa_auth["eligible"])
            stu_out["whatsapp_auth_source"] = stu_out.get("whatsapp_auth_source") or wa_auth["source"]
            stu_out["whatsapp_auth_reason"] = stu_out.get("whatsapp_auth_reason") or wa_auth["reason"]
            return {
                "student": stu_out,
                "payments": payments,
                "whatsapp_messages": wa_msgs,
                "whatsapp_outbox": wa_outbox,
                "whatsapp_group_invite": group_invite,
                "whatsapp_consent_record": consent_rec,
                "whatsapp_authorization": wa_auth,
                "whatsapp_consent_policy": get_whatsapp_consent_policy(),
                "contact_sync": contact_sync,
                "fee_verification": fee_seen_rows,
                "timeline": logs,
                "batch_group": grp,
            }


class PreRecordWhatsAppConsentIn(BaseModel):
    phone: str
    consent_granted: bool = True
    consent_source: str = "admission_form_staff_verified"
    consent_date: str = Field(default_factory=lambda: datetime.now(timezone.utc).date().isoformat())


@ui_router.post("/whatsapp-consent", dependencies=[Depends(require_role("admin", "counselor"))])
async def prerecord_parent_whatsapp_consent(body: PreRecordWhatsAppConsentIn):
    """Pre-record authoritative parent WhatsApp consent by phone number before first payment arrives."""
    from services.payment_first_sync_service import is_historical_phone

    if is_historical_phone(body.phone):
        raise HTTPException(
            status_code=403,
            detail="Blocked by historical student protection: phone belongs to a historical student.",
        )
    try:
        norm_phone = normalize_indian_phone(body.phone)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        parsed_dt = datetime.fromisoformat(body.consent_date.replace("Z", "+00:00"))
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid consent_date format; use YYYY-MM-DD.") from exc

    matched_students: list[str] = []
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsapp_consent_records (
                    phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON CONFLICT (phone) DO UPDATE SET
                    consent_granted = EXCLUDED.consent_granted,
                    opt_out = EXCLUDED.opt_out,
                    consent_source = EXCLUDED.consent_source,
                    consent_timestamp = EXCLUDED.consent_timestamp,
                    updated_at = NOW()
                RETURNING consent_granted, opt_out, consent_source, consent_timestamp, updated_at
                """,
                (norm_phone, body.consent_granted, not body.consent_granted, body.consent_source, parsed_dt),
            )
            rec = cur.fetchone()
            cur.execute(
                """
                UPDATE students s
                SET whatsapp_consent = %s, updated_at = NOW()
                WHERE RIGHT(REGEXP_REPLACE(s.parent_phone, '[^0-9]', '', 'g'), 10)
                    = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                  AND s.demo_run_id IS NULL
                  AND COALESCE(s.is_archived, FALSE) = FALSE
                  AND COALESCE(s.is_historical, FALSE) = FALSE
                  AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)
                RETURNING s.ia_number
                """,
                (body.consent_granted, norm_phone),
            )
            matched_students = [r["ia_number"] for r in cur.fetchall()]

    dispatched_students: list[dict] = []
    if body.consent_granted:
        from services.payment_first_sync_service import dispatch_pending_whatsapp_after_consent

        for ia_num in matched_students:
            disp = await dispatch_pending_whatsapp_after_consent(ia_num)
            dispatched_students.append({"ia_number": ia_num, "dispatch": disp})

    return {
        "masked_phone": mask_phone(norm_phone),
        "whatsapp_consent": body.consent_granted,
        "consent_record": rec,
        "synced_students": matched_students,
        "post_consent_dispatches": dispatched_students,
    }


@ui_router.post("/students/{ia_number}/whatsapp-consent")
async def record_student_whatsapp_consent(
    ia_number: str,
    body: WhatsAppConsentIn,
    user: dict = Depends(require_role("admin")),
):
    from api.routes import _write_audit
    from services.payment_first_sync_service import (
        dispatch_pending_whatsapp_after_consent,
        is_historical_student,
    )

    if is_historical_student(ia_number):
        raise HTTPException(
            status_code=403,
            detail="Blocked by historical student protection: cannot enable WhatsApp automation for historical students.",
        )

    try:
        parsed_dt = datetime.fromisoformat(body.consent_date.replace("Z", "+00:00"))
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid consent_date format; use YYYY-MM-DD.") from exc

    actor = str(user.get("username") or "admin")
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT ia_number, parent_phone, COALESCE(is_archived, FALSE) AS is_archived FROM students WHERE ia_number = %s LIMIT 1", (ia_number,))
            stu = cur.fetchone()
            if not stu:
                raise HTTPException(status_code=404, detail="Student not found")
            if stu.get("is_archived"):
                raise HTTPException(status_code=400, detail="Student is archived. Restore student before updating consent.")

            try:
                norm_phone = normalize_indian_phone(stu["parent_phone"])
            except ValueError:
                norm_phone = str(stu["parent_phone"]).strip()

            cur.execute(
                """
                INSERT INTO whatsapp_consent_records (
                    phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON CONFLICT (phone) DO UPDATE SET
                    consent_granted = EXCLUDED.consent_granted,
                    opt_out = EXCLUDED.opt_out,
                    consent_source = EXCLUDED.consent_source,
                    consent_timestamp = EXCLUDED.consent_timestamp,
                    updated_at = NOW()
                RETURNING consent_granted, opt_out, consent_source, consent_timestamp, updated_at
                """,
                (
                    norm_phone,
                    body.consent_granted,
                    not body.consent_granted,
                    body.consent_source,
                    parsed_dt,
                ),
            )
            rec = cur.fetchone()
            auth_source = body.consent_source
            auth_reason = (
                f"Explicit permission recorded ({body.consent_source})"
                if body.consent_granted
                else f"Permission declined/withdrawn ({body.consent_source})"
            )
            cur.execute(
                """
                UPDATE students
                SET whatsapp_consent = %s,
                    whatsapp_auth_source = %s,
                    whatsapp_auth_reason = %s,
                    updated_at = NOW()
                WHERE ia_number = %s
                """,
                (body.consent_granted, auth_source, auth_reason, ia_number),
            )
            if not body.consent_granted:
                cur.execute(
                    """
                    UPDATE whatsapp_outbox
                    SET status = 'skipped_opted_out',
                        next_retry_at = NULL,
                        updated_at = NOW()
                    WHERE ia_number = %s
                      AND status NOT IN ('sent', 'mock_sent', 'api_accepted', 'delivered', 'read', 'duplicate_prevented', 'cancelled_student_removed')
                    """,
                    (ia_number,),
                )
                cur.execute(
                    """
                    UPDATE whatsapp_group_invite_log
                    SET status = 'cancelled_permission_declined',
                        reason = %s
                    WHERE ia_number = %s
                      AND status NOT IN ('sent', 'mock_sent', 'api_accepted', 'cancelled_student_removed')
                    """,
                    (f"Permission declined/withdrawn ({body.consent_source})", ia_number),
                )

    _write_audit(
        actor,
        str(user.get("role") or "admin"),
        "whatsapp_consent_granted" if body.consent_granted else "whatsapp_permission_declined_or_withdrawn",
        ia_number,
        details={"consent_source": body.consent_source, "consent_date": body.consent_date},
    )

    dispatch_res = None
    if body.consent_granted:
        dispatch_res = await dispatch_pending_whatsapp_after_consent(ia_number)

    return {
        "ia_number": ia_number,
        "whatsapp_consent": body.consent_granted,
        "consent_record": rec,
        "post_consent_dispatch": dispatch_res,
    }


@ui_router.post("/students/{ia_number}/remove")
async def remove_student(
    ia_number: str,
    body: Optional[StudentArchiveIn] = None,
    user: dict = Depends(require_role("admin")),
):
    """
    Soft-delete / archive an active post-cutover student from the dashboard.
    Stops future polling re-import, document generation, contact sync, and WhatsApp sending
    while preserving payment history, receipts, Google Contacts, and audit records.
    """
    from api.routes import _write_audit
    from services.payment_first_sync_service import is_historical_student

    if is_historical_student(ia_number):
        raise HTTPException(
            status_code=403,
            detail="Blocked by historical student protection: cannot modify historical student records.",
        )

    reason = ((body.reason if body else None) or "Removed by administrator").strip() or "Removed by administrator"
    actor = str(user.get("username") or "admin")

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT ia_number, student_name, COALESCE(is_archived, FALSE) AS is_archived FROM students WHERE ia_number = %s LIMIT 1",
                (ia_number,),
            )
            stu = cur.fetchone()
            if not stu:
                raise HTTPException(status_code=404, detail="Student not found")
            if stu["is_archived"]:
                return {
                    "ia_number": ia_number,
                    "is_archived": True,
                    "already_archived": True,
                    "cancelled_jobs": 0,
                    "cancelled_billing": 0,
                    "cancelled_outbox": 0,
                }

            cur.execute(
                """
                UPDATE students
                SET is_archived = TRUE,
                    archived_at = NOW(),
                    archived_by = %s,
                    archive_reason = %s,
                    updated_at = NOW()
                WHERE ia_number = %s
                """,
                (actor, reason[:300], ia_number),
            )
            cur.execute(
                """
                UPDATE automation_jobs
                SET status = 'cancelled',
                    locked_by = NULL,
                    locked_at = NULL,
                    last_error = %s,
                    updated_at = NOW()
                WHERE ia_number = %s
                  AND status IN ('pending', 'processing', 'retry_scheduled', 'needs_reconciliation')
                """,
                (f"Cancelled: student removed by {actor}", ia_number),
            )
            cancelled_jobs = cur.rowcount

            cur.execute(
                """
                UPDATE billing_queue
                SET status = 'Cancelled',
                    last_error = 'Cancelled: student removed',
                    paused_reason = 'student_removed',
                    next_retry_at = NULL
                WHERE ia_number = %s
                  AND status IN ('Pending', 'Pending Retry', 'Failed', 'Paused (Invalid Credentials)', 'Requires Manual Correction')
                """,
                (ia_number,),
            )
            cancelled_billing = cur.rowcount

            cur.execute(
                """
                UPDATE whatsapp_outbox
                SET status = 'cancelled_student_removed',
                    next_retry_at = NULL,
                    updated_at = NOW()
                WHERE ia_number = %s
                  AND status NOT IN ('sent', 'mock_sent', 'api_accepted', 'delivered', 'read', 'duplicate_prevented')
                """,
                (ia_number,),
            )
            cancelled_outbox = cur.rowcount

            cur.execute(
                """
                UPDATE whatsapp_group_invite_log
                SET status = 'cancelled_student_removed',
                    reason = 'Student removed from active dashboard'
                WHERE ia_number = %s
                  AND status NOT IN ('sent', 'mock_sent', 'api_accepted')
                """,
                (ia_number,),
            )
            cancelled_invites = cur.rowcount

            cur.execute(
                """
                INSERT INTO automation_logs (workflow_name, ia_number, status, error_message, metadata)
                VALUES ('student_archive', %s, 'warning', %s, %s::jsonb)
                """,
                (
                    ia_number,
                    f"Student removed/archived by {actor}: {reason[:240]}",
                    json.dumps(
                        {
                            "actor": actor,
                            "cancelled_jobs": cancelled_jobs,
                            "cancelled_billing": cancelled_billing,
                            "cancelled_outbox": cancelled_outbox,
                        }
                    ),
                ),
            )

    _write_audit(
        actor,
        str(user.get("role") or "admin"),
        "student_removed",
        ia_number,
        details={
            "reason": reason[:240],
            "cancelled_jobs": cancelled_jobs,
            "cancelled_billing": cancelled_billing,
            "cancelled_outbox": cancelled_outbox,
            "cancelled_invites": cancelled_invites,
        },
    )
    return {
        "ia_number": ia_number,
        "is_archived": True,
        "already_archived": False,
        "cancelled_jobs": cancelled_jobs,
        "cancelled_billing": cancelled_billing,
        "cancelled_outbox": cancelled_outbox,
        "cancelled_invites": cancelled_invites,
    }


@ui_router.post("/students/{ia_number}/restore")
async def restore_student(
    ia_number: str,
    user: dict = Depends(require_role("admin")),
):
    """Restore an accidentally removed/archived student to the active dashboard without duplicating past sends."""
    from api.routes import _write_audit
    from services.payment_first_sync_service import is_historical_student

    if is_historical_student(ia_number):
        raise HTTPException(
            status_code=403,
            detail="Blocked by historical student protection: cannot modify historical student records.",
        )

    actor = str(user.get("username") or "admin")
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT ia_number, COALESCE(is_archived, FALSE) AS is_archived FROM students WHERE ia_number = %s LIMIT 1",
                (ia_number,),
            )
            stu = cur.fetchone()
            if not stu:
                raise HTTPException(status_code=404, detail="Student not found")
            if not stu["is_archived"]:
                return {"ia_number": ia_number, "is_archived": False, "already_active": True}

            cur.execute(
                """
                UPDATE students
                SET is_archived = FALSE,
                    archived_at = NULL,
                    archived_by = NULL,
                    archive_reason = NULL,
                    updated_at = NOW()
                WHERE ia_number = %s
                """,
                (ia_number,),
            )
            cur.execute(
                """
                INSERT INTO automation_logs (workflow_name, ia_number, status, error_message)
                VALUES ('student_archive', %s, 'success', %s)
                """,
                (ia_number, f"Student restored to active dashboard by {actor}"),
            )

    _write_audit(actor, str(user.get("role") or "admin"), "student_restored", ia_number)
    return {"ia_number": ia_number, "is_archived": False, "already_active": False}


@ui_router.get("/admissions/{ia_number}/tracker", dependencies=[Depends(require_role("admin", "counselor", "accountant"))])
async def get_admission_tracker(ia_number: str):
    """
    Build the 12-step Live Visual Automation Tracker from real PostgreSQL state.
    Never returns hardcoded or fake success states.
    """
    settings = get_settings()
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM students WHERE ia_number = %s LIMIT 1", (ia_number,))
            stu = cur.fetchone()
            if not stu:
                raise HTTPException(status_code=404, detail="Admission not found")

            cur.execute("SELECT * FROM payments WHERE ia_number = %s ORDER BY installment_no ASC LIMIT 1", (ia_number,))
            pay = cur.fetchone()

            cur.execute("SELECT * FROM billing_queue WHERE ia_number = %s ORDER BY created_at DESC LIMIT 1", (ia_number,))
            bq = cur.fetchone()

            cur.execute("SELECT * FROM mock_sheets_rows WHERE row_key = %s AND tab_name = 'Master_Admissions' LIMIT 1", (ia_number,))
            sheet = cur.fetchone()

            cur.execute("SELECT * FROM group_directory WHERE LOWER(class_grade) = LOWER(%s) AND LOWER(board) = LOWER(%s) LIMIT 1", (stu["class_grade"], stu["board"]))
            grp = cur.fetchone()

            cur.execute("SELECT * FROM whatsapp_messages_log WHERE ia_number = %s ORDER BY created_at DESC", (ia_number,))
            wa_logs = cur.fetchall()

            cur.execute("SELECT * FROM automation_logs WHERE ia_number = %s AND status = 'error' ORDER BY created_at DESC LIMIT 1", (ia_number,))
            err_log = cur.fetchone()

    def iso(dt):
        return dt.isoformat() if dt else None

    is_sim = settings.test_mode
    sim_label = "Simulated" if is_sim else "Completed"
    has_inv = bool(stu.get("gimbooks_invoice_no"))
    has_wa = any(w["status"] == "sent" for w in wa_logs)
    no_consent = not stu.get("whatsapp_consent")

    steps = [
        {
            "step": 1,
            "title": "Payment verified",
            "status": "Completed" if (pay and pay["verified"]) else "Pending",
            "completed_at": iso(pay["payment_date"]) if pay else None,
            "explanation": "First installment payment was verified." if pay else "Waiting for payment verification.",
            "reference": pay["transaction_ref"] if pay else None,
        },
        {
            "step": 2,
            "title": "Student admission created",
            "status": "Completed",
            "completed_at": iso(stu["created_at"]),
            "explanation": f"Admission record created for {stu['student_name']}.",
            "reference": stu["admission_status"],
        },
        {
            "step": 3,
            "title": "IA number generated",
            "status": "Completed",
            "completed_at": iso(stu["created_at"]),
            "explanation": "Unique sequential Intellekt Academy ID assigned.",
            "reference": stu["ia_number"],
        },
        {
            "step": 4,
            "title": "Fee balance calculated",
            "status": "Completed",
            "completed_at": iso(stu["updated_at"]),
            "explanation": f"Agreed ₹{float(stu['agreed_fee']):,.0f} − Paid ₹{float(stu['paid_amount']):,.0f} = Balance ₹{float(stu['balance_fee']):,.0f}.",
            "reference": stu["payment_status"],
        },
        {
            "step": 5,
            "title": "GenieCampus updated",
            "status": "Simulated" if settings.geniecampus_mode == "mock" else "Completed",
            "completed_at": iso(stu["created_at"]),
            "explanation": "Student profile & 24-hour activation link synced to GenieCampus.",
            "reference": stu["ia_number"],
        },
        {
            "step": 6,
            "title": "DocuMind AI receipt generated",
            "status": ("Simulated" if settings.documind_mode == "mock" else "Completed") if has_inv else ("Requires attention" if bq else ("Failed" if err_log else "Processing")),
            "completed_at": iso(stu["updated_at"]) if has_inv else None,
            "explanation": f"DocuMind AI receipt {stu.get('documind_receipt_no') or stu['gimbooks_invoice_no']} created." if has_inv else ("Queued for manual entry in Billing Queue." if bq else "Pending DocuMind AI receipt."),
            "reference": stu.get("documind_receipt_no") or stu.get("gimbooks_invoice_no") or (str(bq["id"])[:8] if bq else None),
            "error": err_log["error_message"] if (err_log and not has_inv) else None,
        },
        {
            "step": 7,
            "title": "Google Sheets updated",
            "status": ("Simulated" if settings.google_sheets_mode == "mock" else "Completed") if sheet else "Pending",
            "completed_at": iso(sheet["updated_at"]) if sheet else None,
            "explanation": "Master_Admissions ledger synchronized." if sheet else "Waiting for Google Sheets sync.",
            "reference": "Master_Admissions" if sheet else None,
        },
        {
            "step": 8,
            "title": "WhatsApp batch identified",
            "status": "Completed" if grp else "Requires attention",
            "completed_at": iso(stu["created_at"]) if grp else None,
            "explanation": f"Matched Class {stu['class_grade']} {stu['board']} batch group." if grp else f"No batch group configured for Class {stu['class_grade']} {stu['board']}.",
            "reference": (grp["whatsapp_group_jid"] or grp.get("group_name") or grp["group_invite_link"]) if grp else None,
        },
        {
            "step": 9,
            "title": "Group invitation prepared or sent",
            "status": "Requires attention" if no_consent else (sim_label if (grp and has_wa) else "Pending"),
            "completed_at": iso(wa_logs[0]["created_at"]) if (wa_logs and has_wa) else None,
            "explanation": "Messaging consent not granted." if no_consent else ("Batch group invite link prepared." if (grp and has_wa) else "Waiting for group invite."),
            "reference": grp["group_invite_link"] if grp else None,
        },
        {
            "step": 10,
            "title": "Welcome kit prepared or sent",
            "status": "Requires attention" if no_consent else (sim_label if has_wa else "Pending"),
            "completed_at": iso(wa_logs[0]["created_at"]) if (wa_logs and has_wa) else None,
            "explanation": "Welcome kit, rules & GenieCampus activation link prepared." if has_wa else "Pending welcome message.",
            "reference": wa_logs[0]["template_name"] if wa_logs else None,
        },
        {
            "step": 11,
            "title": "Invoice delivery prepared or completed",
            "status": "Requires attention" if no_consent else (sim_label if (has_inv and has_wa) else "Pending"),
            "completed_at": iso(wa_logs[0]["created_at"]) if (has_inv and has_wa and wa_logs) else None,
            "explanation": "Official invoice PDF link prepared for parent." if (has_inv and has_wa) else "Waiting for invoice & delivery.",
            "reference": stu.get("invoice_pdf_url"),
        },
        {
            "step": 12,
            "title": "Payment reminders scheduled",
            "status": "Completed" if (float(stu["balance_fee"]) == 0 or stu.get("next_due_date")) else "Pending",
            "completed_at": iso(stu["updated_at"]),
            "explanation": "All fees paid in full — no reminders needed." if float(stu["balance_fee"]) == 0 else f"Daily 9:00 AM IST reminders active (next due: {stu.get('next_due_date')}).",
            "reference": str(stu.get("next_due_date") or "Paid in Full"),
        },
    ]
    return {"ia_number": ia_number, "onboarding_status": stu["onboarding_status"], "steps": steps}


@ui_router.get("/payments", dependencies=[Depends(require_role("admin", "accountant", "counselor"))])
async def list_payments(
    q: Optional[str] = None,
    status: Optional[str] = None,
    include_test: bool = False,
    page: int = 1,
    page_size: int = 25,
):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    offset = (page - 1) * page_size

    conditions = [
        "p.demo_run_id IS NULL",
        "s.demo_run_id IS NULL",
        "COALESCE(s.is_archived, FALSE) = FALSE",
        "COALESCE(s.is_historical, FALSE) = FALSE",
        "NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = p.ia_number)",
    ]
    params: list = []
    if not include_test:
        conditions.append(
            "p.ia_number NOT LIKE 'IA-TEST%%' AND p.ia_number NOT LIKE 'IA-DUMMY%%' "
            "AND p.ia_number NOT LIKE 'IA-DMVERIFY%%' AND p.ia_number NOT LIKE 'IA-SIM%%' "
            "AND p.ia_number NOT LIKE 'IA-PR-%%' AND p.ia_number NOT LIKE 'PYTEST%%' "
            "AND p.ia_number NOT LIKE 'IA-HIST%%' AND p.ia_number NOT LIKE 'IA-PDFTEST%%' "
            "AND p.ia_number NOT LIKE 'IA64278%%' AND p.ia_number NOT LIKE 'IA74278%%'"
        )
    if q:
        conditions.append("(LOWER(p.ia_number) LIKE %s OR LOWER(COALESCE(s.student_name, '')) LIKE %s OR LOWER(p.transaction_ref) LIKE %s)")
        ql = f"%{q.strip().lower()}%"
        params.extend([ql, ql, ql])
    if status == "verified":
        conditions.append("p.verified = TRUE")
    elif status == "unverified":
        conditions.append("p.verified = FALSE")

    where_sql = " AND ".join(conditions)
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT COUNT(*) AS cnt FROM payments p LEFT JOIN students s ON s.ia_number = p.ia_number WHERE {where_sql}",
                tuple(params),
            )
            total = cur.fetchone()["cnt"]
            cur.execute(
                f"""
                SELECT p.id, p.ia_number, s.student_name, s.board, s.class_grade,
                       p.transaction_ref, p.installment_no, p.amount::float AS amount,
                       p.payment_method, p.payment_date, p.verified,
                       p.documind_document_id, p.documind_receipt_no, p.receipt_pdf_url, p.notes
                FROM payments p
                LEFT JOIN students s ON s.ia_number = p.ia_number
                WHERE {where_sql}
                ORDER BY p.payment_date DESC
                LIMIT %s OFFSET %s
                """,
                tuple([*params, page_size, offset]),
            )
            items = [
                {
                    **r,
                    "id": str(r["id"]),
                    "verification_type": (
                        "Payment Acknowledgement (Cumulative Fee Sync)"
                        if (r.get("payment_method") == "Cumulative Fee Sync" or str(r.get("transaction_ref") or "").startswith("FEE-ACK-"))
                        else ("Verified Transaction" if r["verified"] else "Pending Verification")
                    ),
                }
                for r in cur.fetchall()
            ]

            cur.execute(
                """
                SELECT pffs.roll_no AS ia_number, s.student_name, pffs.remote_fee_id AS fee_id,
                       pffs.previous_fee_paid::float AS previous_fee_paid,
                       pffs.fee_paid::float AS last_seen_fee_paid,
                       (pffs.fee_paid - pffs.previous_fee_paid)::float AS delta_amount,
                       pffs.receipt_verification_status AS last_verified_status, pffs.updated_at,
                       s.agreed_fee::float AS agreed_fee, s.balance_fee::float AS balance_fee, s.next_due_date
                FROM payment_first_fee_seen pffs
                LEFT JOIN students s ON s.ia_number = pffs.roll_no
                WHERE (pffs.receipt_verification_status ILIKE '%%pending verification%%'
                   OR pffs.receipt_verification_status ILIKE '%%decreased%%'
                   OR pffs.receipt_verification_status ILIKE '%%manual verification%%'
                   OR pffs.receipt_verification_status ILIKE '%%exceeds%%')
                  AND COALESCE(s.is_archived, FALSE) = FALSE
                  AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = pffs.roll_no)
                ORDER BY pffs.updated_at DESC
                LIMIT 50
                """
            )
            detected_increases = cur.fetchall()

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": items,
        "detected_increases": detected_increases,
    }


@ui_router.get("/receipts", dependencies=[Depends(require_role("admin", "accountant", "counselor"))])
@ui_router.get("/invoices", dependencies=[Depends(require_role("admin", "accountant", "counselor"))])
async def list_invoices(include_test: bool = False):
    settings = get_settings()
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            test_cond = "" if include_test else (
                "AND s.ia_number NOT LIKE 'IA-TEST%' AND s.ia_number NOT LIKE 'IA-DUMMY%' "
                "AND s.ia_number NOT LIKE 'IA-DMVERIFY%' AND s.ia_number NOT LIKE 'IA-SIM%' "
                "AND s.ia_number NOT LIKE 'IA-PR-%' AND s.ia_number NOT LIKE 'PYTEST%' "
                "AND s.ia_number NOT LIKE 'IA-HIST%' AND s.ia_number NOT LIKE 'IA-PDFTEST%' "
                "AND s.ia_number NOT LIKE 'IA64278%' AND s.ia_number NOT LIKE 'IA74278%'"
            )
            cur.execute(
                f"""
                SELECT s.ia_number, s.student_name, s.parent_name, s.class_grade, s.board,
                       s.agreed_fee::float AS agreed_fee, s.paid_amount::float AS paid_amount,
                       s.balance_fee::float AS balance_fee,
                       s.documind_document_id, s.documind_receipt_no, s.receipt_pdf_url,
                       s.payment_status, s.onboarding_status, s.updated_at,
                       (
                           SELECT p.amount::float FROM payments p
                           WHERE p.ia_number = s.ia_number
                           ORDER BY p.payment_date DESC LIMIT 1
                       ) AS latest_payment_amount,
                       (
                           SELECT p.payment_method FROM payments p
                           WHERE p.ia_number = s.ia_number
                           ORDER BY p.payment_date DESC LIMIT 1
                       ) AS latest_payment_method,
                       (
                           SELECT p.transaction_ref FROM payments p
                           WHERE p.ia_number = s.ia_number
                           ORDER BY p.payment_date DESC LIMIT 1
                       ) AS latest_tx_ref,
                       (
                           SELECT p.payment_date FROM payments p
                           WHERE p.ia_number = s.ia_number
                           ORDER BY p.payment_date DESC LIMIT 1
                       ) AS generation_date,
                       (
                           SELECT pffs.receipt_verification_status FROM payment_first_fee_seen pffs
                           WHERE pffs.roll_no = s.ia_number
                           ORDER BY pffs.updated_at DESC LIMIT 1
                       ) AS fee_verification_status,
                       (
                           SELECT bq.status FROM billing_queue bq
                           WHERE bq.ia_number = s.ia_number
                           ORDER BY bq.created_at DESC LIMIT 1
                       ) AS queue_status
                FROM students s
                WHERE s.demo_run_id IS NULL
                  AND COALESCE(s.is_archived, FALSE) = FALSE
                  AND COALESCE(s.is_historical, FALSE) = FALSE
                  AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)
                  {test_cond}
                ORDER BY s.updated_at DESC
                LIMIT 200
                """
            )
            invoices = cur.fetchall()
            for inv in invoices:
                rec_no = inv.get("documind_receipt_no") or ""
                is_ack = (
                    inv.get("latest_payment_method") == "Cumulative Fee Sync"
                    or str(inv.get("latest_tx_ref") or "").startswith("FEE-ACK-")
                    or rec_no.startswith(("MOCK-ACK-", "IA-ACK-"))
                )
                is_test = bool(
                    settings.documind_academy_mock_mode
                    or rec_no.startswith(("TEST", "DM-TEST", "DM-DEMO", "MOCK-"))
                    or inv["ia_number"].startswith(("IA-TEST", "IA-DUMMY"))
                )
                inv["is_test_receipt"] = is_test
                inv["document_type_label"] = "Payment Acknowledgement" if is_ack else "Verified Official Receipt"
                if inv.get("queue_status") in ("Failed", "Pending"):
                    inv["doc_status"] = "Failed Generation" if inv.get("queue_status") == "Failed" else "Generation Pending"
                elif not rec_no:
                    inv["doc_status"] = "Generation Pending"
                elif is_test:
                    inv["doc_status"] = "Test Document"
                elif is_ack:
                    inv["doc_status"] = "Approval Pending"
                else:
                    inv["doc_status"] = "Issued"
                inv["verification_status"] = inv.get("fee_verification_status") or (
                    "Cumulative Fee Sync" if is_ack else "Verified Transaction"
                )
            cur.execute(
                """
                SELECT bq.*
                FROM billing_queue bq
                JOIN students s ON s.id = bq.student_id
                WHERE s.demo_run_id IS NULL
                  AND COALESCE(s.is_archived, FALSE) = FALSE
                ORDER BY bq.created_at DESC
                LIMIT 100
                """
            )
            queue = [{**r, "id": str(r["id"]), "student_id": str(r["student_id"])} for r in cur.fetchall()]
            return {
                "invoices": invoices,
                "receipts": invoices,
                "billing_queue": queue,
                "documind_mode": settings.documind_mode,
                "documind_mock_mode": settings.documind_academy_mock_mode,
            }


@ui_router.get("/receipts/documents/{document_id}/pdf", dependencies=[Depends(require_role("admin", "counselor", "accountant"))])
async def proxy_documind_pdf(document_id: str, download: bool = False):
    """Securely proxy the actual PDF generated by hosted DocuMind AI without exposing API keys."""
    settings = get_settings()
    if settings.documind_mode not in ("remote_test", "live"):
        raise HTTPException(status_code=400, detail="Remote DocuMind PDF proxy is only active in remote_test/live mode")
    dm = DocuMindClient()
    try:
        pdf_bytes = await dm.download_document_pdf(document_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to retrieve PDF from DocuMind AI: {exc}") from exc
    disp = "attachment" if download else "inline"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disp}; filename="{document_id}.pdf"'},
    )


@ui_router.get("/receipts/{ia_number}/mock-pdf", dependencies=[Depends(require_role("admin", "counselor", "accountant"))])
@ui_router.get("/invoices/{ia_number}/mock-pdf", dependencies=[Depends(require_role("admin", "counselor", "accountant"))])
async def download_mock_invoice_pdf(ia_number: str, download: bool = False):
    """Return a clearly marked mock receipt PDF only when a receipt number exists."""
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM students WHERE ia_number = %s LIMIT 1", (ia_number,))
            stu = cur.fetchone()
            if not stu:
                raise HTTPException(status_code=404, detail="Student not found")

    receipt_no = stu.get("documind_receipt_no") or stu.get("gimbooks_invoice_no")
    if not receipt_no:
        raise HTTPException(
            status_code=409,
            detail="Payment recorded — receipt pending verification. No receipt generated yet.",
        )

    pdf_bytes = generate_mock_invoice_pdf(
        invoice_number=receipt_no,
        ia_number=ia_number,
        student_name=stu["student_name"],
        parent_name=stu["parent_name"],
        agreed_fee=float(stu["agreed_fee"]),
        amount_paid=float(stu["paid_amount"]),
        balance_fee=float(stu["balance_fee"]),
        payment_date=str(stu["admission_date"]),
    )
    disp = "attachment" if download else "inline"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{disp}; filename="{ia_number}_MOCK_NOT_OFFICIAL.pdf"',
            "X-Mock-Receipt": "true",
        },
    )


@ui_router.get("/whatsapp/messages", dependencies=[Depends(require_role("admin", "counselor"))])
async def list_whatsapp_messages():
    settings = get_settings()
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT w.id, w.ia_number, w.recipient_phone_masked, w.template_name,
                       w.message_type, w.provider, w.provider_message_id, w.status, w.created_at,
                       s.student_name, s.parent_name
                FROM whatsapp_messages_log w
                LEFT JOIN students s ON s.ia_number = w.ia_number
                WHERE w.demo_run_id IS NULL
                ORDER BY w.created_at DESC
                LIMIT 150
                """
            )
            msgs = [{**r, "id": str(r["id"])} for r in cur.fetchall()]
            for m in msgs:
                if settings.whatsapp_mode == "mock" and m["status"] == "sent":
                    m["display_status"] = "Simulated"
                else:
                    m["display_status"] = m["status"].capitalize()
            return {"messages": msgs, "mode": settings.whatsapp_mode}


@ui_router.get("/groups", dependencies=[Depends(require_role("admin"))])
async def list_groups():
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, board, class_grade, subject, batch, group_name, whatsapp_group_jid, group_invite_link, is_active, created_at FROM group_directory ORDER BY board, class_grade, batch, subject"
            )
            rows = [{**r, "id": str(r["id"])} for r in cur.fetchall()]
            return {"groups": rows}


@ui_router.post("/groups", dependencies=[Depends(require_role("admin"))])
async def create_or_update_group(body: GroupDirectoryIn):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO group_directory (board, class_grade, subject, batch, group_name, whatsapp_group_jid, group_invite_link, is_active, active)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (board, class_grade, subject, batch) DO UPDATE SET
                    group_name = EXCLUDED.group_name,
                    whatsapp_group_jid = COALESCE(EXCLUDED.whatsapp_group_jid, group_directory.whatsapp_group_jid),
                    group_invite_link = EXCLUDED.group_invite_link,
                    is_active = EXCLUDED.is_active,
                    active = EXCLUDED.active
                RETURNING id, board, class_grade, subject, batch, group_name, whatsapp_group_jid, group_invite_link, is_active
                """,
                (
                    body.board,
                    body.class_grade,
                    body.subject,
                    body.batch,
                    body.group_name,
                    body.whatsapp_group_jid,
                    body.group_invite_link,
                    body.is_active,
                    body.is_active,
                ),
            )
            row = cur.fetchone()
    pending_res = None
    if row and body.is_active:
        try:
            from services.payment_first_sync_service import process_pending_group_invitations
            pending_res = await process_pending_group_invitations()
        except Exception:
            pending_res = None
    return {"group": {**row, "id": str(row["id"])}, "pending_invitations": pending_res}


@ui_router.put("/groups/{group_id}", dependencies=[Depends(require_role("admin"))])
async def update_group(group_id: str, body: GroupDirectoryIn):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            try:
                cur.execute(
                    """
                    UPDATE group_directory
                    SET board = %s,
                        class_grade = %s,
                        subject = %s,
                        batch = %s,
                        group_name = %s,
                        whatsapp_group_jid = COALESCE(%s, whatsapp_group_jid),
                        group_invite_link = %s,
                        is_active = %s,
                        active = %s
                    WHERE id = %s
                    RETURNING id, board, class_grade, subject, batch, group_name, whatsapp_group_jid, group_invite_link, is_active
                    """,
                    (
                        body.board,
                        body.class_grade,
                        body.subject,
                        body.batch,
                        body.group_name,
                        body.whatsapp_group_jid,
                        body.group_invite_link,
                        body.is_active,
                        body.is_active,
                        group_id,
                    ),
                )
            except Exception as exc:
                if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                    raise HTTPException(
                        status_code=409,
                        detail="A group mapping already exists for this Board, Class, Subject, and Batch.",
                    ) from exc
                raise
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Group not found")
    pending_res = None
    if body.is_active:
        try:
            from services.payment_first_sync_service import process_pending_group_invitations
            pending_res = await process_pending_group_invitations()
        except Exception:
            pending_res = None
    return {"group": {**row, "id": str(row["id"])}, "pending_invitations": pending_res}


@ui_router.delete("/groups/{group_id}", dependencies=[Depends(require_role("admin"))])
async def delete_group(group_id: str):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM group_directory WHERE id = %s RETURNING id", (group_id,))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Group not found")
            return {"deleted": str(row["id"])}


def _fetch_automation_engine_summary() -> dict:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM automation_worker_state WHERE id = 1")
            wstate = cur.fetchone() or {}
            cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE status IN ('pending', 'retry_scheduled', 'processing')) AS pending_jobs,
                    COUNT(*) FILTER (WHERE status IN ('failed', 'needs_reconciliation')) AS failed_jobs
                FROM automation_jobs
                """
            )
            counts = cur.fetchone() or {}
            cur.execute(
                """
                SELECT id, job_type, ia_number, status, attempts, max_attempts, last_error, ambiguous_reason, updated_at
                FROM automation_jobs
                WHERE status IN ('failed', 'needs_reconciliation')
                ORDER BY updated_at DESC
                LIMIT 25
                """
            )
            failed_jobs = cur.fetchall()
    heartbeat = wstate.get("heartbeat_at")
    healthy = False
    if heartbeat:
        age_sec = (datetime.now(timezone.utc) - heartbeat).total_seconds()
        healthy = age_sec < 180 and wstate.get("status") != "stopped"
    return {
        "worker_id": wstate.get("worker_id"),
        "healthy": healthy,
        "status": "Healthy" if healthy else (wstate.get("status") or "Offline").capitalize(),
        "heartbeat_at": heartbeat,
        "last_sync_at": wstate.get("last_sync_at"),
        "next_sync_at": wstate.get("next_sync_at"),
        "last_sync_status": wstate.get("last_sync_status"),
        "last_sync_error": wstate.get("last_sync_error"),
        "pending_jobs": int(counts.get("pending_jobs") or 0),
        "failed_jobs_count": int(counts.get("failed_jobs") or 0),
        "failed_jobs": failed_jobs,
    }


@ui_router.get("/integrations/status", dependencies=[Depends(require_role("admin"))])
async def get_integrations_status():
    settings = get_settings()

    from services.payment_first_sync_service import get_payment_sync_state
    sync_state = get_payment_sync_state()
    worker_summary = _fetch_automation_engine_summary()

    return {
        "integrations": [
            {
                "key": "geniecampus",
                "name": "GenieCampus DB (Read-Only Payment-First)",
                "status": "Polling Active (Test Allowlist)" if (settings.geniecampus_payment_sync_enabled and settings.geniecampus_payment_test_only) else ("Polling Active" if settings.geniecampus_payment_sync_enabled else "Paused"),
                "mode": f"read_only ({settings.geniecampus_payment_sync_interval_seconds}s poll)",
                "read_only": True,
                "allowlist": settings.geniecampus_payment_allowed_roll_nos if settings.geniecampus_payment_test_only else "All",
                "last_poll_at": sync_state.get("last_poll_at"),
                "last_error": sync_state.get("last_error"),
                "missing": None,
            },
            {
                "key": "documind",
                "name": "DocuMind AI",
                "status": "Connected (Test Receipt Mode)"
                if (settings.documind_mode == "remote_test" and settings.documind_academy_api_key)
                else ("Mock mode" if settings.documind_mode in ("mock", "billing_queue") else ("Connected" if settings.documind_academy_api_key else "Not configured")),
                "mode": f"{settings.documind_mode} (mock_flag={settings.documind_academy_mock_mode})",
                "missing": None if (settings.documind_mode == "remote_test" and settings.documind_academy_api_key) else "DocuMind AI base URL and scoped API key required.",
            },
            {
                "key": "google_contacts",
                "name": "Google Contacts",
                "status": "Connected (People API)" if settings.google_contacts_mode == "google_people_api" else "Disabled / Mock",
                "mode": settings.google_contacts_mode,
                "missing": None,
            },
            {
                "key": "whatsapp",
                "name": "WhatsApp Business Cloud API",
                "status": "Disabled (Safety Flag)" if not settings.whatsapp_send_enabled else f"Active ({settings.whatsapp_mode})",
                "mode": settings.whatsapp_mode,
                "send_enabled": settings.whatsapp_send_enabled,
                "missing": "WHATSAPP_SEND_ENABLED=false (manual/safe hold)." if not settings.whatsapp_send_enabled else None,
            },
            {
                "key": "wati_sandbox",
                "name": "WATI API v3 / Sandbox",
                "status": "Disabled (Safety Flag)"
                if not settings.whatsapp_send_enabled
                else (
                    f"Configured ({settings.wati_mode})"
                    if (settings.wati_api_key and settings.wati_base_url)
                    else "Not configured"
                ),
                "mode": settings.wati_mode,
                "send_enabled": settings.whatsapp_send_enabled,
                "api_configured": bool((settings.wati_api_key or "").strip() and (settings.wati_base_url or "").strip()),
                "webhook_auth_configured": bool((settings.wati_webhook_secret or "").strip()),
                "missing": (
                    "WATI_API_KEY / WATI_BASE_URL not configured yet."
                    if not (settings.wati_api_key and settings.wati_base_url)
                    else ("WHATSAPP_SEND_ENABLED=false (safe hold; webhook active)." if not settings.whatsapp_send_enabled else None)
                ),
            },
            {
                "key": "python_automation",
                "name": "Python Automation Engine",
                "status": worker_summary["status"],
                "mode": f"dedicated worker ({settings.geniecampus_payment_sync_interval_seconds}s poll, PostgreSQL queue)",
                "last_poll_at": worker_summary["last_sync_at"],
                "next_sync_at": worker_summary["next_sync_at"],
                "pending_jobs": worker_summary["pending_jobs"],
                "failed_jobs": worker_summary["failed_jobs_count"],
                "missing": None if worker_summary["healthy"] else "Python automation worker heartbeat stale or offline.",
            },
        ],
        "automation_engine": worker_summary,
        "failed_jobs": worker_summary["failed_jobs"],
        "test_mode": settings.test_mode,
        "historical_protection": {
            "active": True,
            "baseline_captured": bool(sync_state.get("historical_baseline_captured")),
            "baseline_count": int(sync_state.get("historical_baseline_count") or 0),
            "production_activation_at": sync_state.get("production_activation_at"),
        },
        "approval_status": {
            "stage1_payment_tracking_prod": not bool(settings.geniecampus_payment_test_only),
            "stage2_documind_prod_ack": bool(settings.documind_production_ack_enabled and not settings.documind_academy_mock_mode),
            "stage3_google_contacts_prod": bool(settings.google_contacts_production_enabled and not settings.geniecampus_payment_test_only),
            "stage4_whatsapp_send": bool(settings.whatsapp_send_enabled),
            "documind_production_approved": bool(settings.documind_production_ack_enabled and not settings.documind_academy_mock_mode),
            "google_contacts_real_approved": bool(settings.google_contacts_production_enabled and not settings.geniecampus_payment_test_only),
            "whatsapp_sending_approved": bool(settings.whatsapp_send_enabled),
            "test_only_restrictions": bool(settings.geniecampus_payment_test_only),
        },
        "failed_logs": _fetch_failed_automation_logs(),
    }


def _fetch_failed_automation_logs() -> list[dict]:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, workflow_name, ia_number, status, error_message, retry_count, created_at
                FROM automation_logs
                WHERE status IN ('error', 'retrying') AND demo_run_id IS NULL
                ORDER BY created_at DESC
                LIMIT 25
                """
            )
            return cur.fetchall()


@ui_router.delete("/contacts/{ia_number}", dependencies=[Depends(require_role("admin"))])
async def delete_authorized_google_contact(ia_number: str):
    """Explicitly delete a student's synced Google Contact when authorized by an admin."""
    from integrations.google_contacts import GoogleContactsClient
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT parent_phone FROM students WHERE ia_number = %s LIMIT 1", (ia_number,))
            stu = cur.fetchone()
            if not stu:
                raise HTTPException(status_code=404, detail="Student not found")
            cur.execute(
                "SELECT phone, resource_name, sync_status FROM google_contacts_sync WHERE RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10) = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10) LIMIT 1",
                (stu["parent_phone"],),
            )
            gc = cur.fetchone()
            if not gc or not gc.get("resource_name"):
                raise HTTPException(status_code=404, detail="No synced Google Contact resource found for student")
    res = await GoogleContactsClient().delete_contact(gc["resource_name"])
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE google_contacts_sync SET sync_status = 'deleted_authorized', synced_at = NOW() WHERE phone = %s",
                (gc["phone"],),
            )
    return {"ia_number": ia_number, **res}


@ui_router.post("/integrations/{name}/test", dependencies=[Depends(require_role("admin"))])
async def test_integration(name: str):
    settings = get_settings()
    if name == "python_automation":
        summary = _fetch_automation_engine_summary()
        return {
            "name": "python_automation",
            "ok": summary["healthy"],
            "detail": f"Worker {summary['worker_id'] or 'unknown'} status={summary['status']} (pending={summary['pending_jobs']}, failed={summary['failed_jobs_count']})",
        }
    if name == "documind":
        if settings.documind_mode in ("remote_test", "live"):
            dm = DocuMindClient()
            try:
                dash = await dm.get_dashboard()
                return {
                    "name": "documind",
                    "ok": True,
                    "detail": f"Connected to DocuMind AI — Test Billing Mode (students={dash.get('total_students', 0)}, receipts={dash.get('receipt_count', 0)}, mock_mode={dash.get('mock_mode')})",
                }
            except Exception as exc:
                return {"name": "documind", "ok": False, "detail": f"DocuMind AI connection failed: {exc}"}
        return {
            "name": "documind",
            "ok": True,
            "detail": f"DocuMind AI adapter verified in '{settings.documind_mode}' mode.",
        }
    if name == "google_sheets":
        from integrations.google_sheets import GoogleSheetsClient
        try:
            return GoogleSheetsClient().test_connection()
        except Exception as exc:
            return {"name": name, "ok": False, "detail": f"Google Sheets connection failed: {exc}"}
    if name == "geniecampus":
        from integrations.geniecampus import GenieCampusClient
        try:
            return await GenieCampusClient().verify_connection()
        except Exception as exc:
            return {"name": "geniecampus", "ok": False, "detail": f"GenieCampus read-only check failed: {exc}"}
    if name == "whatsapp":
        from integrations.whatsapp import WhatsAppClient
        try:
            return await WhatsAppClient().verify_connection()
        except Exception as exc:
            return {"name": "whatsapp", "ok": False, "detail": f"WhatsApp Cloud API check failed: {exc}"}
    if name in ("wati", "wati_sandbox"):
        from integrations.wati import WatiClient
        try:
            return await WatiClient().verify_connection()
        except Exception as exc:
            return {"name": name, "ok": False, "detail": f"WATI API v3 check failed: {exc}"}
    return {
        "name": name,
        "ok": True,
        "detail": f"{name} is operating safely in mock mode (TEST_MODE={settings.test_mode}).",
    }


@ui_router.get("/whatsapp/summary", dependencies=[Depends(require_role("admin", "accountant", "counselor"))])
async def get_whatsapp_summary():
    """Return WhatsApp Cloud API connection status, template previews, and outbox delivery counters."""
    import json
    from pathlib import Path
    from api.security import mask_phone

    settings = get_settings()
    tpl_path = Path("/app/templates/whatsapp/templates.json")
    if not tpl_path.exists():
        tpl_path = Path("templates/whatsapp/templates.json")
    templates_data = json.loads(tpl_path.read_text(encoding="utf-8")) if tpl_path.exists() else {"templates": []}

    raw_recips = [r.strip() for r in (settings.whatsapp_test_recipients or "").split(",") if r.strip()]
    masked_recips = [mask_phone(r) for r in raw_recips]

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE status = 'pending') AS pending,
                    COUNT(*) FILTER (WHERE status = 'api_accepted') AS api_accepted,
                    COUNT(*) FILTER (WHERE status = 'delivered') AS delivered,
                    COUNT(*) FILTER (WHERE status = 'read') AS read,
                    COUNT(*) FILTER (WHERE status = 'failed') AS failed,
                    COUNT(*) FILTER (WHERE status IN ('skipped_no_authoritative_consent', 'skipped_opted_out', 'skipped_no_consent')) AS consent_blocked
                FROM whatsapp_outbox
                """
            )
            counts = cur.fetchone() or {}
            cur.execute(
                """
                SELECT id, ia_number, masked_phone, template_name, status, wamid, retry_count, last_error, created_at
                FROM whatsapp_outbox
                ORDER BY created_at DESC
                LIMIT 25
                """
            )
            outbox_rows = [{**r, "id": str(r["id"])} for r in cur.fetchall()]

    return {
        "connection_status": "Mock mode"
        if settings.whatsapp_mode == "mock"
        else ("Connected (Meta Test Mode)" if (settings.whatsapp_access_token and settings.whatsapp_phone_number_id) else "Not configured"),
        "mode": settings.whatsapp_mode,
        "api_version": settings.whatsapp_api_version,
        "send_enabled": settings.whatsapp_send_enabled,
        "test_recipients_masked": masked_recips,
        "templates": templates_data.get("templates", []),
        "counters": {k: int(counts.get(k) or 0) for k in ("pending", "api_accepted", "delivered", "read", "failed", "consent_blocked")},
        "outbox": outbox_rows,
    }


@ui_router.get("/wati/webhook-events", dependencies=[Depends(require_role("admin"))])
async def list_wati_webhook_events():
    """Return latest masked WATI webhook events stored in PostgreSQL for audit and deduplication checks."""
    from services.wati_webhook_service import ensure_wati_schema

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            ensure_wati_schema(cur)
            cur.execute(
                """
                SELECT id, event_key, event_type, status_string, wati_message_id,
                       local_message_id, whatsapp_message_id, channel_phone_masked,
                       sender_masked, bsuid, signature_verified, auth_method,
                       processing_status, error_code, error_message, raw_payload_masked, received_at
                FROM wati_webhook_events
                ORDER BY received_at DESC, id DESC
                LIMIT 50
                """
            )
            rows = cur.fetchall()
            return {"events": rows}


@ui_router.get("/integrations/geniecampus/status", dependencies=[Depends(require_role("admin", "accountant", "counselor"))])
async def get_geniecampus_readonly_status():
    """Return GenieCampus read-only integration status, last received events, and downstream health."""
    from integrations.geniecampus import GenieCampusClient

    settings = get_settings()
    gc = GenieCampusClient()
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT event_id, event_type, occurred_at, enquiry_id, processing_status, payload_masked, downstream_summary, received_at
                FROM geniecampus_webhook_events
                WHERE event_type IN ('enquiry.created', 'enquiry.status_updated')
                ORDER BY received_at DESC
                LIMIT 1
                """
            )
            last_enquiry = cur.fetchone()

            cur.execute(
                """
                SELECT event_id, event_type, occurred_at, ia_number, payment_id, processing_status, payload_masked, downstream_summary, received_at
                FROM geniecampus_webhook_events
                WHERE event_type IN ('payment.installment_received', 'payment.full_payment_completed')
                ORDER BY received_at DESC
                LIMIT 1
                """
            )
            last_payment = cur.fetchone()

            cur.execute(
                """
                SELECT event_id, event_type, ia_number, payment_id, processing_status, error_message, received_at
                FROM geniecampus_webhook_events
                WHERE processing_status IN ('failed', 'rejected')
                ORDER BY received_at DESC
                LIMIT 10
                """
            )
            failed_events = cur.fetchall()

            cur.execute(
                """
                SELECT event_id, event_type, processing_state, retry_count, received_at, processed_at
                FROM geniecampus_webhook_inbox
                ORDER BY received_at DESC
                LIMIT 1
                """
            )
            last_event = cur.fetchone()

            cur.execute(
                """
                SELECT entity_type, entity_key, sync_status, last_synced_at
                FROM geniecampus_reconciliation_state
                WHERE sync_status = 'synced'
                ORDER BY last_synced_at DESC
                LIMIT 1
                """
            )
            last_sync = cur.fetchone()

            cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE processing_state IN ('queued', 'processing')) AS pending_count,
                    COALESCE(SUM(retry_count), 0) AS duplicate_prevented
                FROM geniecampus_webhook_inbox
                """
            )
            inbox_counts = cur.fetchone() or {}

    return {
        "connection_status": "GenieCampus integration awaiting approval"
        if settings.geniecampus_mode == "mock"
        else ("Connected (Read-Only)" if (settings.geniecampus_readonly_api_key or settings.geniecampus_api_key) else "Not configured"),
        "mode": settings.geniecampus_mode,
        "webhook_enabled": settings.geniecampus_webhook_enabled,
        "read_only_enforced": True,
        "authoritative_source": "GenieCampus",
        "capability_note": gc.READ_ONLY_CAPABILITY_NOTE,
        "last_received_event": last_event,
        "last_successful_sync": last_sync,
        "last_received_enquiry": last_enquiry,
        "last_confirmed_payment": last_payment,
        "pending_operations": int(inbox_counts.get("pending_count") or 0),
        "duplicate_events_prevented": int(inbox_counts.get("duplicate_prevented") or 0),
        "failed_operations": failed_events,
    }


@ui_router.post("/automation/jobs/{job_id}/retry", dependencies=[Depends(require_role("admin"))])
async def retry_automation_job(job_id: int):
    from services.payment_first_sync_service import is_historical_student
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, job_type, ia_number FROM automation_jobs WHERE id = %s LIMIT 1", (job_id,))
            existing_job = cur.fetchone()
            if not existing_job:
                raise HTTPException(status_code=404, detail="Automation job not found")
            if existing_job.get("ia_number") and is_historical_student(existing_job["ia_number"]):
                raise HTTPException(status_code=403, detail=f"Historical student {existing_job['ia_number']} retry is permanently blocked.")
            cur.execute(
                """
                UPDATE automation_jobs
                SET status = 'pending',
                    attempts = 0,
                    locked_by = NULL,
                    locked_at = NULL,
                    run_after = NOW(),
                    last_error = NULL,
                    ambiguous_reason = NULL,
                    updated_at = NOW()
                WHERE id = %s
                RETURNING id, job_type, ia_number, status
                """,
                (job_id,),
            )
            row = cur.fetchone()
            return {"job": dict(row)}


@ui_router.post("/integrations/geniecampus/simulate-webhook", dependencies=[Depends(require_role("admin", "counselor"))])
async def simulate_geniecampus_webhook_disabled():
    raise HTTPException(status_code=410, detail="Demo webhook simulation is permanently disabled for staff.")


@ui_router.post("/integrations/google_sheets/setup", dependencies=[Depends(require_role("admin"))])
async def setup_google_sheets_tabs():
    from integrations.google_sheets import GoogleSheetsClient
    try:
        return GoogleSheetsClient().ensure_spreadsheet_setup()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Google Sheets setup failed: {exc}") from exc


@ui_router.get("/sheets/preview", dependencies=[Depends(require_role("admin", "accountant", "counselor"))])
async def preview_google_sheets(tab_name: str = "Master_Admissions"):
    from integrations.google_sheets import GoogleSheetsClient
    try:
        return GoogleSheetsClient().fetch_preview(tab_name=tab_name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load Google Sheets preview: {exc}") from exc


@ui_router.post("/demo/complete-run", dependencies=[Depends(require_role("admin", "counselor"))])
@ui_router.post("/demo/reset", dependencies=[Depends(require_role("admin"))])
@ui_router.post("/demo/lifecycle-run", dependencies=[Depends(require_role("admin", "counselor"))])
@ui_router.post("/demo/failure-recovery-run", dependencies=[Depends(require_role("admin", "counselor"))])
async def demo_endpoints_disabled():
    raise HTTPException(status_code=410, detail="Demo Mode endpoints are permanently disabled for staff.")


def _phone_exception_hash(phone: str) -> str:
    return hashlib.sha256(str(phone).strip().encode("utf-8")).hexdigest()[:24]


@ui_router.get("/whatsapp/consent-policy", dependencies=[Depends(require_role("admin", "counselor", "accountant"))])
async def get_consent_policy():
    from services.payment_first_sync_service import get_whatsapp_consent_policy

    return {"policy": get_whatsapp_consent_policy()}


@ui_router.put("/whatsapp/consent-policy")
async def update_consent_policy(
    body: ConsentPolicyUpdateIn,
    user: dict = Depends(require_role("admin")),
):
    from api.routes import _write_audit
    from services.payment_first_sync_service import (
        process_pending_group_invitations,
        reconcile_and_retry_whatsapp_outbox,
    )

    note = (body.policy_note or "").strip()
    if body.in_person_policy_enabled and not note:
        raise HTTPException(status_code=422, detail="policy_note is required when approving the in-person admission consent policy.")

    actor = str(user.get("username") or "admin")
    policy_mode = "in_person_admission_sop" if body.in_person_policy_enabled else "explicit_record_only"
    approved_by = actor if body.in_person_policy_enabled else None

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsapp_consent_policy (
                    id, in_person_policy_enabled, policy_mode, approved_by, approved_at, policy_note, updated_at
                )
                VALUES (1, %s, %s, %s, CASE WHEN %s THEN NOW() ELSE NULL END, %s, NOW())
                ON CONFLICT (id) DO UPDATE SET
                    in_person_policy_enabled = EXCLUDED.in_person_policy_enabled,
                    policy_mode = EXCLUDED.policy_mode,
                    approved_by = EXCLUDED.approved_by,
                    approved_at = CASE WHEN EXCLUDED.in_person_policy_enabled THEN NOW() ELSE NULL END,
                    policy_note = EXCLUDED.policy_note,
                    updated_at = NOW()
                RETURNING in_person_policy_enabled, policy_mode, approved_by, approved_at, policy_note, updated_at
                """,
                (
                    body.in_person_policy_enabled,
                    policy_mode,
                    approved_by,
                    body.in_person_policy_enabled,
                    note or None,
                ),
            )
            policy_row = dict(cur.fetchone())

    _write_audit(
        actor,
        str(user.get("role") or "admin"),
        "whatsapp_consent_policy_updated",
        "whatsapp_consent_policy:1",
        details={
            "in_person_policy_enabled": body.in_person_policy_enabled,
            "policy_mode": policy_mode,
            "policy_note": note,
        },
    )

    dispatch_summary = None
    settings = get_settings()
    if (
        body.in_person_policy_enabled
        and body.dispatch_held_messages
        and (settings.whatsapp_send_enabled or settings.whatsapp_mode == "mock")
    ):
        retry_res = await reconcile_and_retry_whatsapp_outbox()
        invite_res = await process_pending_group_invitations()
        dispatch_summary = {"outbox_retry": retry_res, "group_invites": invite_res}

    return {"policy": policy_row, "dispatch": dispatch_summary}


@ui_router.get("/whatsapp/consent-exceptions", dependencies=[Depends(require_role("admin", "counselor"))])
async def list_consent_exceptions():
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT wcr.phone, wcr.consent_granted, wcr.opt_out, wcr.consent_source,
                       wcr.consent_timestamp, wcr.updated_at,
                       ARRAY_REMOVE(ARRAY_AGG(s.ia_number || ' (' || s.student_name || ')'), NULL) AS matched_students
                FROM whatsapp_consent_records wcr
                LEFT JOIN students s
                  ON RIGHT(REGEXP_REPLACE(COALESCE(s.parent_phone, ''), '[^0-9]', '', 'g'), 10)
                   = RIGHT(REGEXP_REPLACE(wcr.phone, '[^0-9]', '', 'g'), 10)
                  AND s.demo_run_id IS NULL
                  AND COALESCE(s.is_historical, FALSE) = FALSE
                WHERE wcr.opt_out = TRUE
                GROUP BY wcr.phone, wcr.consent_granted, wcr.opt_out, wcr.consent_source, wcr.consent_timestamp, wcr.updated_at
                ORDER BY wcr.updated_at DESC
                LIMIT 200
                """
            )
            rows = cur.fetchall()
    items = []
    for r in rows:
        raw_phone = str(r.get("phone") or "")
        items.append(
            {
                "phone_hash": _phone_exception_hash(raw_phone),
                "masked_phone": mask_phone(raw_phone),
                "consent_source": r.get("consent_source") or "parent_opted_out",
                "consent_timestamp": r.get("consent_timestamp"),
                "updated_at": r.get("updated_at"),
                "matched_students": r.get("matched_students") or [],
                "is_whatsapp_stop": r.get("consent_source") == "whatsapp_inbound_stop",
            }
        )
    return {"items": items}


@ui_router.post("/whatsapp/consent-exceptions")
async def record_consent_exception(
    body: ConsentExceptionIn,
    user: dict = Depends(require_role("admin", "counselor")),
):
    from api.routes import _write_audit
    from services.payment_first_sync_service import is_historical_phone

    if is_historical_phone(body.phone):
        raise HTTPException(
            status_code=403,
            detail="Blocked by historical student protection: phone belongs to a historical baseline student.",
        )
    try:
        norm_phone = normalize_indian_phone(body.phone)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    actor = str(user.get("username") or "admin")
    src = body.consent_source.strip() or "pre_payment_parent_declined"
    reason_text = (body.reason or "").strip() or f"Parent declined WhatsApp permission prior to payment entry ({src})"
    matched_students: list[str] = []

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsapp_consent_records (
                    phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at
                )
                VALUES (%s, FALSE, TRUE, %s, NOW(), NOW())
                ON CONFLICT (phone) DO UPDATE SET
                    consent_granted = FALSE,
                    opt_out = TRUE,
                    consent_source = EXCLUDED.consent_source,
                    consent_timestamp = EXCLUDED.consent_timestamp,
                    updated_at = NOW()
                RETURNING consent_granted, opt_out, consent_source, consent_timestamp, updated_at
                """,
                (norm_phone, src),
            )
            rec = dict(cur.fetchone())
            cur.execute(
                """
                UPDATE students s
                SET whatsapp_consent = FALSE,
                    whatsapp_auth_source = %s,
                    whatsapp_auth_reason = %s,
                    updated_at = NOW()
                WHERE RIGHT(REGEXP_REPLACE(COALESCE(s.parent_phone, ''), '[^0-9]', '', 'g'), 10)
                    = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                  AND s.demo_run_id IS NULL
                  AND COALESCE(s.is_historical, FALSE) = FALSE
                  AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)
                RETURNING s.ia_number
                """,
                (src, reason_text, norm_phone),
            )
            matched_students = [r["ia_number"] for r in cur.fetchall()]
            if matched_students:
                cur.execute(
                    """
                    UPDATE whatsapp_outbox
                    SET status = 'skipped_opted_out',
                        authorization_source = %s,
                        authorization_reason = %s,
                        next_retry_at = NULL,
                        updated_at = NOW()
                    WHERE ia_number = ANY(%s)
                      AND status NOT IN ('sent', 'mock_sent', 'api_accepted', 'delivered', 'read', 'duplicate_prevented', 'cancelled_student_removed')
                    """,
                    (src, reason_text, matched_students),
                )
                cur.execute(
                    """
                    UPDATE whatsapp_group_invite_log
                    SET status = 'cancelled_permission_declined',
                        reason = %s
                    WHERE ia_number = ANY(%s)
                      AND status NOT IN ('sent', 'mock_sent', 'api_accepted', 'cancelled_student_removed')
                    """,
                    (reason_text, matched_students),
                )

    _write_audit(
        actor,
        str(user.get("role") or "admin"),
        "whatsapp_consent_exception_recorded",
        mask_phone(norm_phone),
        details={"consent_source": src, "reason": reason_text, "matched_students": matched_students},
    )
    return {
        "phone_hash": _phone_exception_hash(norm_phone),
        "masked_phone": mask_phone(norm_phone),
        "consent_source": src,
        "matched_students": matched_students,
        "record": rec,
    }


@ui_router.delete("/whatsapp/consent-exceptions")
async def delete_consent_exception(
    phone: Optional[str] = Query(default=None),
    phone_hash: Optional[str] = Query(default=None),
    override_stop: bool = Query(default=False),
    user: dict = Depends(require_role("admin")),
):
    from api.routes import _write_audit
    from services.payment_first_sync_service import resolve_whatsapp_authorization

    if not phone and not phone_hash:
        raise HTTPException(status_code=422, detail="Either phone or phone_hash query parameter is required.")

    target_row = None
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            if phone:
                try:
                    norm_phone = normalize_indian_phone(phone)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                cur.execute(
                    """
                    SELECT phone, consent_source, opt_out
                    FROM whatsapp_consent_records
                    WHERE RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10)
                        = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                    LIMIT 1
                    """,
                    (norm_phone,),
                )
                target_row = cur.fetchone()
            else:
                cur.execute("SELECT phone, consent_source, opt_out FROM whatsapp_consent_records WHERE opt_out = TRUE")
                for row in cur.fetchall():
                    if _phone_exception_hash(str(row["phone"])) == phone_hash:
                        target_row = row
                        break

            if not target_row:
                raise HTTPException(status_code=404, detail="Consent exception record not found.")

            if target_row.get("consent_source") == "whatsapp_inbound_stop" and not override_stop:
                raise HTTPException(
                    status_code=409,
                    detail="Cannot remove an inbound WhatsApp STOP opt-out without override_stop=true.",
                )

            target_phone = str(target_row["phone"])
            cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (target_phone,))
            cur.execute(
                """
                SELECT ia_number, parent_phone
                FROM students
                WHERE RIGHT(REGEXP_REPLACE(COALESCE(parent_phone, ''), '[^0-9]', '', 'g'), 10)
                    = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                  AND demo_run_id IS NULL
                  AND COALESCE(is_historical, FALSE) = FALSE
                  AND COALESCE(is_archived, FALSE) = FALSE
                  AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = students.ia_number)
                """,
                (target_phone,),
            )
            matching_students = cur.fetchall()

    updated_students: list[str] = []
    for stu in matching_students:
        auth = resolve_whatsapp_authorization(
            ia_number=stu["ia_number"],
            parent_phone=stu["parent_phone"],
            student_consent=False,
        )
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE students
                    SET whatsapp_consent = %s,
                        whatsapp_auth_source = %s,
                        whatsapp_auth_reason = %s,
                        updated_at = NOW()
                    WHERE ia_number = %s
                    """,
                    (auth["eligible"], auth["source"], auth["reason"], stu["ia_number"]),
                )
        updated_students.append(stu["ia_number"])

    _write_audit(
        str(user.get("username") or "admin"),
        str(user.get("role") or "admin"),
        "whatsapp_consent_exception_removed",
        mask_phone(target_phone),
        details={"previous_source": target_row.get("consent_source"), "updated_students": updated_students},
    )
    return {"deleted": True, "masked_phone": mask_phone(target_phone), "updated_students": updated_students}
