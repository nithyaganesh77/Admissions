import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from api.config import get_settings
from api.db import get_db_conn
from api.security import (
    check_webhook_rate_limit,
    create_access_token,
    mask_phone,
    mask_pii_payload,
    pwd_context,
    require_api_key,
    require_api_key_or_user,
    require_role,
    sanitize_text,
    verify_geniecampus_webhook_signature,
    verify_webhook_hmac,
)
from integrations.documind import DocuMindClient
from integrations.geniecampus import GenieCampusClient
from integrations.google_sheets import GoogleSheetsClient
from integrations.whatsapp import WhatsAppClient
from services.geniecampus_webhook_service import ConflictingEventIdError, process_geniecampus_webhook_event
from services.admission_service import (
    confirm_admission_and_first_payment,
    record_subsequent_installment,
)
from services.billing_queue_service import retry_billing_queue_item, retry_due_billing_items

router = APIRouter(prefix="/api/v1", tags=["Admissions API"])


# --- Pydantic Schemas ---
class EnquiryIn(BaseModel):
    external_lead_id: Optional[str] = None
    student_name: str = Field(..., min_length=1, max_length=150)
    parent_name: str = Field(..., min_length=1, max_length=150)
    parent_phone: str = Field(..., min_length=10, max_length=20)
    student_phone: Optional[str] = None
    class_grade: str = Field(..., min_length=1, max_length=30)
    board: str = Field(..., min_length=1, max_length=50)
    subjects: list[str] = Field(default_factory=list)
    enquiry_source: str = Field(default="walk_in", pattern="^(walk_in|phone_call|whatsapp|web_form)$")
    whatsapp_consent: bool = False
    assigned_counselor: Optional[str] = None
    notes: Optional[str] = None
    demo_run_id: Optional[str] = None


class AdmissionConfirmIn(BaseModel):
    enquiry_id: Optional[str] = None
    admission_status: str = "Converted"
    payment_verified: bool = True
    student_name: str = Field(..., min_length=1, max_length=150)
    parent_name: str = Field(..., min_length=1, max_length=150)
    parent_phone: str = Field(..., min_length=10, max_length=20)
    student_phone: Optional[str] = None
    class_grade: str = Field(..., min_length=1, max_length=30)
    board: str = Field(..., min_length=1, max_length=50)
    subjects: list[str] = Field(default_factory=list)
    whatsapp_consent: bool = False
    gross_fee: Optional[float] = Field(default=None, ge=0)
    discount_amount: float = Field(default=0, ge=0)
    agreed_fee: float = Field(..., ge=0)
    paid_amount: float = Field(..., gt=0)
    total_terms: int = Field(default=1, ge=1, le=12)
    next_due_date: Optional[str] = None
    transaction_ref: str = Field(..., min_length=3, max_length=128)
    payment_method: str = "UPI"
    idempotency_key: Optional[str] = None
    demo_run_id: Optional[str] = None


class InstallmentIn(BaseModel):
    ia_number: str = Field(..., min_length=5, max_length=20)
    payment_verified: bool = True
    amount: float = Field(..., gt=0)
    transaction_ref: str = Field(..., min_length=3, max_length=128)
    payment_method: str = "UPI"
    next_due_date: Optional[str] = None
    notes: Optional[str] = None


class InvoiceRequestIn(BaseModel):
    ia_number: str
    student_id: Optional[str] = None
    payment_id: Optional[str] = None
    customer_name: str
    customer_phone: str
    amount_paid: float
    agreed_fee: float
    balance_fee: float
    total_terms: int = 1
    transaction_ref: str
    resume_webhook_url: Optional[str] = None
    simulate_failure: bool = False


class BillingQueueCompleteIn(BaseModel):
    invoice_number: str = Field(..., min_length=2, max_length=64)
    invoice_pdf_url: str = Field(..., min_length=8)
    operator_notes: Optional[str] = None


class SheetsSyncIn(BaseModel):
    tab_name: str = Field(..., pattern="^(Master_Admissions|Group_Directory|Enquiries|Payment_History|Billing_Queue|Automation_Logs)$")
    values: list | dict
    row_key: Optional[str] = None
    simulate_failure: bool = False


class WhatsAppSendIn(BaseModel):
    ia_number: Optional[str] = None
    to_phone: str
    template_name: str
    message_type: str = "transactional"
    body_params: list[str] = Field(default_factory=list)
    consent_granted: bool = True
    document_url: Optional[str] = None
    document_filename: Optional[str] = None
    simulate_failure: bool = False


class EnquiryStatusUpdateIn(BaseModel):
    followup_status: str
    next_followup_at: Optional[str] = None
    assigned_counselor: Optional[str] = None
    notes: Optional[str] = None
    demo_run_id: Optional[str] = None


class DemoTriggerIn(BaseModel):
    webhook_path: str
    payload: dict = Field(default_factory=dict)


class LoginIn(BaseModel):
    username: str
    password: str


class LogEventIn(BaseModel):
    workflow_name: str
    execution_id: Optional[str] = None
    ia_number: Optional[str] = None
    status: str = Field(pattern="^(success|error|warning|retrying)$")
    error_message: Optional[str] = None
    retry_count: int = 0
    metadata: dict = Field(default_factory=dict)


# --- Helper ---
def _write_audit(actor: str, role: str, action: str, resource: str, ip: str = "", details: dict | None = None):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO audit_logs (actor, role, action, resource, ip_address, details)
                VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                """,
                (actor, role, action, resource, ip, json.dumps(details or {})),
            )


# --- Auth Endpoints ---
@router.post("/auth/login")
async def login(body: LoginIn, request: Request):
    settings = get_settings()
    role = None
    valid = False

    if body.username == settings.admin_username:
        role = "admin"
        if settings.admin_password_hash:
            valid = pwd_context.verify(body.password, settings.admin_password_hash)
        elif settings.app_env == "development" and body.password == "Admin@12345":
            valid = True
    elif body.username == settings.staff_username:
        role = "counselor"
        if settings.staff_password_hash:
            valid = pwd_context.verify(body.password, settings.staff_password_hash)
        elif settings.app_env == "development" and body.password == "Staff@12345":
            valid = True
    elif body.username == settings.accountant_username:
        role = "accountant"
        if settings.accountant_password_hash:
            valid = pwd_context.verify(body.password, settings.accountant_password_hash)
        elif settings.app_env == "development" and body.password == "Accountant@12345":
            valid = True

    if not valid or not role:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    token = create_access_token(body.username, role)
    _write_audit(body.username, role, "login", "auth", request.client.host if request.client else "")
    return {"access_token": token, "token_type": "bearer", "role": role, "username": body.username}


@router.get("/activate")
async def activate_student_account(ia: str, token: str):
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, ia_number, student_name, activation_token_expires_at, account_activated
                FROM students
                WHERE ia_number = %s AND activation_token_hash = %s
                LIMIT 1
                """,
                (ia, token_hash),
            )
            student = cur.fetchone()
            if not student:
                raise HTTPException(status_code=400, detail="Invalid activation link")
            if student["account_activated"]:
                return {"status": "already_activated", "ia_number": ia}
            if student["activation_token_expires_at"] < datetime.now(timezone.utc):
                raise HTTPException(status_code=400, detail="Activation link has expired")

            cur.execute(
                "UPDATE students SET account_activated = TRUE, updated_at = NOW() WHERE id = %s",
                (student["id"],),
            )
            return {
                "status": "activated",
                "ia_number": ia,
                "student_name": student["student_name"],
                "message": "Account activated successfully. You may now set your password in GenieCampus.",
            }


# --- Pre-payment Enquiry Endpoints (Permanently Disabled in Payment-First Architecture) ---
@router.post("/enquiries", dependencies=[Depends(require_api_key)])
async def create_or_update_enquiry_disabled():
    raise HTTPException(
        status_code=410,
        detail="Pre-payment enquiry automation is permanently disabled. System is payment-first.",
    )


@router.get("/enquiries/followups", dependencies=[Depends(require_api_key_or_user)])
async def get_followups_disabled():
    raise HTTPException(
        status_code=410,
        detail="Enquiry follow-up automation is permanently disabled. System is payment-first.",
    )


@router.patch("/enquiries/{enquiry_id}/status", dependencies=[Depends(require_api_key_or_user)])
async def patch_enquiry_status_disabled(enquiry_id: str):
    raise HTTPException(
        status_code=410,
        detail="Enquiry status automation is permanently disabled. System is payment-first.",
    )


@router.post("/enquiries/followups/{enquiry_id}/mark-reminded", dependencies=[Depends(require_api_key)])
async def mark_enquiry_reminded_disabled(enquiry_id: str):
    raise HTTPException(
        status_code=410,
        detail="Enquiry follow-up reminders are permanently disabled. System is payment-first.",
    )


@router.get("/groups/lookup", dependencies=[Depends(require_api_key_or_user)])
async def lookup_batch_group(
    class_grade: str,
    board: str,
    subject: Optional[str] = None,
    batch: Optional[str] = None,
):
    from services.group_directory_service import find_matching_group

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            row = find_matching_group(
                cur,
                board=board,
                class_grade=class_grade,
                subjects=subject,
                batch=batch,
            )
            if not row:
                return {"found": False, "class_grade": class_grade, "board": board, "group_invite_link": None}
            return {
                "found": True,
                "class_grade": row["class_grade"],
                "board": row["board"],
                "subject": row.get("subject"),
                "batch": row.get("batch"),
                "group_name": row.get("group_name"),
                "whatsapp_group_jid": row.get("whatsapp_group_jid"),
                "group_invite_link": row["group_invite_link"],
            }


# --- Admission & Payment Endpoints ---
async def verify_admission_webhook_sig(
    request: Request,
    x_webhook_signature: Optional[str] = Header(default=None),
):
    settings = get_settings()
    if x_webhook_signature is not None:
        raw_bytes = await request.body()
        if not verify_webhook_hmac(raw_bytes, x_webhook_signature):
            raise HTTPException(status_code=401, detail="Invalid webhook HMAC signature")
    elif settings.app_env == "production":
        raise HTTPException(status_code=401, detail="Missing X-Webhook-Signature in production")


@router.post("/admissions/confirm", dependencies=[Depends(require_api_key), Depends(verify_admission_webhook_sig)])
async def confirm_admission(body: AdmissionConfirmIn):
    from services.payment_first_sync_service import is_historical_student
    ia_num = getattr(body, "ia_number", None)
    if ia_num and is_historical_student(ia_num):
        raise HTTPException(
            status_code=403,
            detail="Blocked by historical student protection: cannot run first-payment onboarding for historical student.",
        )
    if getattr(body, "parent_phone", None):
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT s.ia_number FROM students s
                    WHERE RIGHT(REGEXP_REPLACE(s.parent_phone, '[^0-9]', '', 'g'), 10)
                        = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                      AND (
                          s.is_historical = TRUE
                          OR EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)
                      )
                    LIMIT 1
                    """,
                    (body.parent_phone,),
                )
                if cur.fetchone():
                    raise HTTPException(
                        status_code=403,
                        detail="Blocked by historical student protection: phone belongs to a historical student.",
                    )

    try:
        result = confirm_admission_and_first_payment(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not result["idempotent_replay"]:
        settings = get_settings()
        result["geniecampus"] = {
            "mode": settings.geniecampus_mode,
            "read_only": True,
            "status": "skipped_read_only",
            "ia_number": result["student"]["ia_number"],
            "detail": "GenieCampus is authoritative; outbound student updates are disabled.",
        }
    return result


@router.post("/payments/installment", dependencies=[Depends(require_api_key)])
async def add_installment(body: InstallmentIn):
    from services.payment_first_sync_service import is_historical_student
    if is_historical_student(body.ia_number):
        raise HTTPException(status_code=403, detail=f"Historical student {body.ia_number} is protected from automatic onboarding/payment triggers.")
    try:
        return record_subsequent_installment(body.model_dump())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# --- DocuMind AI Receipt & Billing Queue ---
@router.post("/receipts/generate", dependencies=[Depends(require_api_key)])
@router.post("/invoices/generate", dependencies=[Depends(require_api_key)])
async def generate_receipt(body: InvoiceRequestIn):
    from services.payment_first_sync_service import is_historical_student
    if is_historical_student(body.ia_number):
        raise HTTPException(status_code=403, detail=f"Historical student {body.ia_number} is protected from automatic DocuMind document generation.")
    settings = get_settings()
    if body.simulate_failure and settings.test_mode:
        raise HTTPException(status_code=502, detail="Simulated DocuMind AI API failure (TEST_MODE)")
    dm = DocuMindClient()
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            # Prevent duplicate receipt for same payment transaction_ref
            cur.execute(
                "SELECT documind_document_id, COALESCE(documind_receipt_no, gimbooks_invoice_no) AS rec_no, COALESCE(receipt_pdf_url, invoice_pdf_url) AS pdf_url FROM payments WHERE transaction_ref = %s LIMIT 1",
                (body.transaction_ref,),
            )
            existing = cur.fetchone()
            if existing and existing["rec_no"]:
                return {
                    "idempotent_replay": True,
                    "provider": "documind_ai",
                    "document_id": existing["documind_document_id"],
                    "receipt_number": existing["rec_no"],
                    "invoice_number": existing["rec_no"],
                    "receipt_pdf_url": existing["pdf_url"],
                    "invoice_pdf_url": existing["pdf_url"],
                }

            cur.execute(
                "SELECT student_name, class_grade, board, paid_amount, next_due_date FROM students WHERE ia_number = %s LIMIT 1",
                (body.ia_number,),
            )
            stu_row = cur.fetchone() or {}
            cur.execute(
                "SELECT installment_no, payment_method, payment_date FROM payments WHERE transaction_ref = %s LIMIT 1",
                (body.transaction_ref,),
            )
            pay_row = cur.fetchone() or {}

    req_payload = body.model_dump()
    req_payload["student_name"] = stu_row.get("student_name") or body.customer_name
    req_payload["class_board"] = (
        f"Class {stu_row['class_grade']} {stu_row['board']}"
        if stu_row.get("class_grade")
        else "Class 10 CBSE"
    )
    req_payload["total_paid_amount"] = float(stu_row.get("paid_amount") or body.amount_paid)
    req_payload["next_due_date"] = str(stu_row["next_due_date"]) if stu_row.get("next_due_date") else None
    req_payload["installment_number"] = int(pay_row.get("installment_no") or 1)
    req_payload["payment_method"] = pay_row.get("payment_method") or "UPI"
    p_dt = pay_row.get("payment_date")
    req_payload["payment_date"] = p_dt.date().isoformat() if hasattr(p_dt, "date") else datetime.now(timezone.utc).date().isoformat()

    try:
        resp = await dm.create_receipt(req_payload)
    except Exception as exc:
        import httpx as _httpx
        if isinstance(exc, _httpx.HTTPStatusError):
            raise HTTPException(status_code=exc.response.status_code, detail=exc.response.text) from exc
        raise HTTPException(status_code=502, detail=f"DocuMind AI connection failed: {exc}") from exc

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            if resp.get("queued"):
                cur.execute(
                    """
                    INSERT INTO billing_queue (
                        student_id, payment_id, ia_number, customer_name, customer_phone,
                        amount_paid, agreed_fee, balance_fee, total_terms, resume_webhook_url
                    )
                    SELECT id, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    FROM students WHERE ia_number = %s
                    RETURNING id
                    """,
                    (
                        body.payment_id,
                        body.ia_number,
                        sanitize_text(body.customer_name),
                        mask_phone(body.customer_phone),
                        body.amount_paid,
                        body.agreed_fee,
                        body.balance_fee,
                        body.total_terms,
                        body.resume_webhook_url,
                        body.ia_number,
                    ),
                )
                row = cur.fetchone()
                resp["billing_queue_id"] = str(row["id"]) if row else None
            else:
                doc_id = resp.get("document_id")
                rec_no = resp["receipt_number"]
                pdf_url = resp["receipt_pdf_url"]
                cur.execute(
                    "UPDATE students SET documind_document_id = %s, documind_receipt_no = %s, receipt_pdf_url = %s, gimbooks_invoice_no = COALESCE(gimbooks_invoice_no, %s), invoice_pdf_url = COALESCE(invoice_pdf_url, %s), updated_at = NOW() WHERE ia_number = %s",
                    (doc_id, rec_no, pdf_url, rec_no, pdf_url, body.ia_number),
                )
                cur.execute(
                    "UPDATE payments SET documind_document_id = %s, documind_receipt_no = %s, receipt_pdf_url = %s, gimbooks_invoice_no = COALESCE(gimbooks_invoice_no, %s), invoice_pdf_url = COALESCE(invoice_pdf_url, %s) WHERE transaction_ref = %s",
                    (doc_id, rec_no, pdf_url, rec_no, pdf_url, body.transaction_ref),
                )
    return resp


@router.get("/billing-queue", dependencies=[Depends(require_api_key_or_user)])
async def list_billing_queue():
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM billing_queue ORDER BY created_at DESC LIMIT 100")
            rows = cur.fetchall()
            return {"items": [{**r, "id": str(r["id"]), "student_id": str(r["student_id"])} for r in rows]}


@router.post("/billing-queue/{queue_id}/complete", dependencies=[Depends(require_role("admin", "accountant"))])
async def complete_billing_queue(queue_id: str, body: BillingQueueCompleteIn, user: dict = Depends(require_role("admin", "accountant"))):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE billing_queue
                SET status = 'Completed',
                    invoice_number = %s,
                    invoice_pdf_url = %s,
                    operator_notes = %s,
                    completed_at = NOW()
                WHERE id = %s
                RETURNING ia_number, resume_webhook_url
                """,
                (sanitize_text(body.invoice_number), body.invoice_pdf_url, sanitize_text(body.operator_notes), queue_id),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Billing queue item not found")

            cur.execute(
                "UPDATE students SET documind_receipt_no = %s, receipt_pdf_url = %s, gimbooks_invoice_no = COALESCE(gimbooks_invoice_no, %s), invoice_pdf_url = COALESCE(invoice_pdf_url, %s), updated_at = NOW() WHERE ia_number = %s",
                (sanitize_text(body.invoice_number), body.invoice_pdf_url, sanitize_text(body.invoice_number), body.invoice_pdf_url, row["ia_number"]),
            )
    _write_audit(user["username"], user["role"], "complete_billing_queue", queue_id, details={"ia_number": row["ia_number"]})
    return {"status": "completed", "ia_number": row["ia_number"], "invoice_number": body.invoice_number}


@router.post("/billing-queue/{queue_id}/retry", dependencies=[Depends(require_role("admin", "accountant"))])
async def retry_billing_item(queue_id: str, user: dict = Depends(require_role("admin", "accountant"))):
    try:
        res = await retry_billing_queue_item(queue_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _write_audit(user["username"], user["role"], "retry_billing_queue", queue_id, details=res)
    return res


@router.post("/billing-queue/retry-due", dependencies=[Depends(require_api_key_or_user)])
async def retry_due_billing():
    return await retry_due_billing_items()


# --- Google Sheets Sync ---
@router.post("/sheets/sync", dependencies=[Depends(require_api_key)])
async def sync_to_sheets(body: SheetsSyncIn):
    settings = get_settings()
    if body.simulate_failure and settings.test_mode:
        raise HTTPException(status_code=502, detail="Simulated Google Sheets API failure (TEST_MODE)")
    client = GoogleSheetsClient()
    return client.append_row(body.tab_name, body.values, row_key=body.row_key)


# --- WhatsApp Messaging ---
@router.post("/whatsapp/send", dependencies=[Depends(require_api_key)])
async def send_whatsapp(body: WhatsAppSendIn):
    from services.payment_first_sync_service import is_historical_student
    if body.ia_number and is_historical_student(body.ia_number):
        raise HTTPException(
            status_code=403,
            detail="Blocked by historical student protection: cannot send group invitations to historical students.",
        )
    settings = get_settings()
    if body.simulate_failure and settings.test_mode:
        raise HTTPException(status_code=502, detail="Simulated WhatsApp Cloud API failure (TEST_MODE)")
    wa = WhatsAppClient()
    resp = await wa.send_template_message(
        to_phone=body.to_phone,
        template_name=body.template_name,
        body_params=body.body_params,
        consent_granted=body.consent_granted,
        document_url=body.document_url,
        document_filename=body.document_filename,
    )
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsapp_messages_log (
                    ia_number, recipient_phone_masked, template_name, message_type,
                    provider, provider_message_id, status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    body.ia_number,
                    mask_phone(body.to_phone),
                    body.template_name,
                    body.message_type,
                    resp.get("provider", "cloud_api"),
                    resp.get("message_id"),
                    resp.get("status", "sent"),
                ),
            )
    return resp


@router.patch("/students/{ia_number}/onboarding-status", dependencies=[Depends(require_api_key)])
async def update_onboarding_status(ia_number: str, status_value: str):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE students SET onboarding_status = %s, updated_at = NOW() WHERE ia_number = %s RETURNING ia_number, onboarding_status",
                (status_value, ia_number),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Student not found")
            return row


# --- Fee Reminders (Permanently Disabled in Payment-First Architecture) ---
@router.get("/reminders/due", dependencies=[Depends(require_api_key)])
async def fetch_due_reminders_disabled():
    raise HTTPException(
        status_code=410,
        detail="WhatsApp fee reminder automation is permanently disabled.",
    )


@router.post("/reminders/{ia_number}/mark-sent", dependencies=[Depends(require_api_key)])
async def mark_reminder_sent_disabled(ia_number: str):
    raise HTTPException(
        status_code=410,
        detail="WhatsApp fee reminder automation is permanently disabled.",
    )


# --- Logs & Dashboard Metrics ---
@router.post("/logs", dependencies=[Depends(require_api_key)])
async def write_automation_log(body: LogEventIn):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO automation_logs (workflow_name, execution_id, ia_number, status, error_message, retry_count, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                RETURNING id
                """,
                (
                    body.workflow_name,
                    body.execution_id,
                    body.ia_number,
                    body.status,
                    body.error_message,
                    body.retry_count,
                    json.dumps(body.metadata),
                ),
            )
            return {"log_id": cur.fetchone()["id"]}


@router.get("/dashboard/overview", dependencies=[Depends(require_role("admin", "counselor", "accountant"))])
async def dashboard_overview(period: str = "monthly"):
    # Production dashboard strictly excludes historical, demo, and synthetic test records
    # (retaining existing DB rows untouched for historical exclusion & audit).
    real_filter = (
        "s.demo_run_id IS NULL "
        "AND COALESCE(s.is_archived, FALSE) = FALSE "
        "AND COALESCE(s.is_historical, FALSE) = FALSE "
        "AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number) "
        "AND s.ia_number NOT LIKE 'IA-TEST%' "
        "AND s.ia_number NOT LIKE 'IA-DUMMY%' "
        "AND s.ia_number NOT LIKE 'IA-DMVERIFY%' "
        "AND s.ia_number NOT LIKE 'IA-SIM%' "
        "AND s.ia_number NOT LIKE 'IA-PR-%' "
        "AND s.ia_number NOT LIKE 'PYTEST%' "
        "AND s.ia_number NOT LIKE 'IA-HIST%' "
        "AND s.ia_number NOT LIKE 'IA-PDFTEST%' "
        "AND s.ia_number NOT LIKE 'IA64278%' "
        "AND s.ia_number NOT LIKE 'IA74278%'"
    )
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT COUNT(*) AS total_students,
                       COALESCE(SUM(s.agreed_fee), 0) AS total_agreed_fees,
                       COALESCE(SUM(s.paid_amount), 0) AS total_collected,
                       COALESCE(SUM(s.balance_fee), 0) AS total_outstanding,
                       COUNT(*) FILTER (WHERE s.paid_amount >= s.agreed_fee AND s.agreed_fee > 0) AS paid_students,
                       COUNT(*) FILTER (WHERE s.paid_amount > 0 AND s.paid_amount < s.agreed_fee) AS partially_paid_students,
                       COUNT(*) FILTER (WHERE s.paid_amount <= 0) AS unpaid_students,
                       COUNT(*) FILTER (WHERE s.balance_fee > 0 AND s.next_due_date >= CURRENT_DATE AND s.next_due_date <= CURRENT_DATE + INTERVAL '30 days') AS upcoming_due,
                       COUNT(*) FILTER (WHERE s.balance_fee > 0 AND s.next_due_date < CURRENT_DATE) AS overdue,
                       COUNT(*) FILTER (WHERE s.paid_amount > 0 AND s.documind_receipt_no IS NULL) AS pending_receipt_students,
                       COUNT(*) FILTER (WHERE s.onboarding_status != 'Completed') AS onboarding_attention,
                       COUNT(*) FILTER (WHERE s.balance_fee > 0) AS pending_payments_count
                FROM students s
                WHERE {real_filter}
                """
            )
            stu = cur.fetchone()
            cur.execute(
                f"SELECT COUNT(*) AS test_count FROM students s WHERE NOT ({real_filter})"
            )
            test_count = cur.fetchone()["test_count"]
            cur.execute(
                """
                SELECT COUNT(*) AS failed
                FROM automation_logs al
                WHERE al.status = 'error'
                  AND al.demo_run_id IS NULL
                  AND (al.ia_number IS NULL OR NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = al.ia_number))
                """
            )
            logs = cur.fetchone()
            cur.execute(
                """
                SELECT COUNT(*) FILTER (WHERE pffs.receipt_verification_status ILIKE '%%pending verification%%') AS pending_verification,
                       COUNT(*) FILTER (WHERE pffs.receipt_verification_status ILIKE '%%decreased%%'
                                          OR pffs.receipt_verification_status ILIKE '%%manual verification%%'
                                          OR pffs.receipt_verification_status ILIKE '%%exceeds%%') AS decreased_fee
                FROM payment_first_fee_seen pffs
                WHERE NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = pffs.roll_no)
                """
            )
            pffs_counts = cur.fetchone()
            cur.execute(
                f"""
                SELECT s.ia_number, s.admission_date, s.student_name, s.parent_name, s.class_grade, s.board,
                       s.subjects, s.academic_year,
                       s.agreed_fee, s.paid_amount, s.balance_fee, s.payment_status, s.onboarding_status,
                       s.documind_document_id, s.documind_receipt_no, s.receipt_pdf_url,
                       s.next_due_date,
                       CASE
                           WHEN s.balance_fee <= 0 AND s.agreed_fee > 0 THEN 'Fully Paid'
                           WHEN s.next_due_date IS NULL THEN 'Not Scheduled'
                           WHEN s.next_due_date < CURRENT_DATE THEN 'Overdue'
                           WHEN s.next_due_date = CURRENT_DATE THEN 'Due Today'
                           ELSE 'Upcoming'
                       END AS due_status,
                       CASE
                           WHEN s.paid_amount <= 0 THEN 'Not Paid'
                           WHEN s.balance_fee <= 0 AND s.agreed_fee > 0 THEN 'Fully Paid'
                           ELSE 'Partially Paid'
                       END AS payment_status_label
                FROM students s
                WHERE {real_filter}
                ORDER BY s.updated_at DESC
                LIMIT 200
                """
            )
            students = cur.fetchall()
            cur.execute(
                f"""
                SELECT s.ia_number, s.student_name, s.class_grade, s.board, s.agreed_fee, s.paid_amount, s.balance_fee, s.next_due_date,
                       CASE WHEN s.next_due_date < CURRENT_DATE THEN 'Overdue' ELSE 'Upcoming' END AS due_status
                FROM students s
                WHERE {real_filter} AND s.balance_fee > 0
                ORDER BY s.next_due_date ASC NULLS LAST
                LIMIT 25
                """
            )
            upcoming_dues = cur.fetchall()
            cur.execute(
                """
                SELECT pffs.roll_no, s.student_name, pffs.remote_fee_id AS fee_id,
                       pffs.previous_fee_paid::float AS previous_fee_paid,
                       pffs.fee_paid::float AS last_seen_fee_paid,
                       pffs.receipt_verification_status AS last_verified_status, pffs.updated_at
                FROM payment_first_fee_seen pffs
                LEFT JOIN students s ON s.ia_number = pffs.roll_no
                WHERE (pffs.receipt_verification_status ILIKE '%%pending verification%%'
                   OR pffs.receipt_verification_status ILIKE '%%decreased%%'
                   OR pffs.receipt_verification_status ILIKE '%%manual verification%%'
                   OR pffs.receipt_verification_status ILIKE '%%exceeds%%')
                  AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = pffs.roll_no)
                  AND COALESCE(s.is_archived, FALSE) = FALSE
                ORDER BY pffs.updated_at DESC
                LIMIT 50
                """
            )
            pending_verifications = cur.fetchall()
            cur.execute(
                f"""
                SELECT p.ia_number, s.student_name, p.transaction_ref, p.installment_no,
                       p.amount, p.payment_method, p.documind_document_id, p.documind_receipt_no,
                       p.receipt_pdf_url, p.payment_date
                FROM payments p
                JOIN students s ON s.ia_number = p.ia_number
                WHERE p.demo_run_id IS NULL
                  AND {real_filter}
                ORDER BY p.payment_date DESC
                LIMIT 50
                """
            )
            payments = [{**p, "amount": float(p["amount"])} for p in cur.fetchall()]
            cur.execute(
                f"""
                SELECT COUNT(*) AS pending_bq
                FROM billing_queue bq
                JOIN students s ON s.id = bq.student_id
                WHERE bq.status = 'Pending' AND {real_filter}
                """
            )
            bq_count = cur.fetchone()["pending_bq"]
            pending_receipts = max(stu["pending_receipt_students"], bq_count)

            if period == "yearly":
                cur.execute(
                    f"""
                    SELECT TO_CHAR(s.admission_date, 'YYYY') AS month,
                           COUNT(*) AS admissions,
                           COALESCE(SUM(s.paid_amount), 0)::float AS collected
                    FROM students s
                    WHERE {real_filter}
                    GROUP BY TO_CHAR(s.admission_date, 'YYYY')
                    ORDER BY 1 ASC
                    LIMIT 10
                    """
                )
            else:
                cur.execute(
                    f"""
                    SELECT TO_CHAR(s.admission_date, 'Mon YYYY') AS month,
                           COUNT(*) AS admissions,
                           COALESCE(SUM(s.paid_amount), 0)::float AS collected
                    FROM students s
                    WHERE {real_filter}
                    GROUP BY TO_CHAR(s.admission_date, 'Mon YYYY'), DATE_TRUNC('month', s.admission_date)
                    ORDER BY DATE_TRUNC('month', s.admission_date) ASC
                    LIMIT 12
                    """
                )
            monthly = cur.fetchall()
            cur.execute(
                f"""
                SELECT COUNT(*) AS pending_consent
                FROM students s
                LEFT JOIN LATERAL (
                    SELECT consent_granted, opt_out
                    FROM whatsapp_consent_records wcr_inner
                    WHERE RIGHT(REGEXP_REPLACE(s.parent_phone, '[^0-9]', '', 'g'), 10)
                        = RIGHT(REGEXP_REPLACE(wcr_inner.phone, '[^0-9]', '', 'g'), 10)
                    ORDER BY wcr_inner.updated_at DESC
                    LIMIT 1
                ) wcr ON TRUE
                WHERE {real_filter}
                  AND COALESCE(s.paid_amount, 0) > 0
                  AND COALESCE(wcr.opt_out, FALSE) = FALSE
                  AND COALESCE(wcr.consent_granted, FALSE) = FALSE
                  AND COALESCE(s.whatsapp_consent, FALSE) = FALSE
                """
            )
            pending_consent_count = int((cur.fetchone() or {}).get("pending_consent") or 0)

            settings = get_settings()
            from services.payment_first_sync_service import get_payment_sync_state
            return {
                "metrics": {
                    "total_students": stu["total_students"],
                    "confirmed_admissions": stu["total_students"],
                    "paid_students": stu["paid_students"],
                    "partially_paid_students": stu["partially_paid_students"],
                    "unpaid_students": stu["unpaid_students"],
                    "total_agreed_fees": float(stu["total_agreed_fees"]),
                    "total_collected": float(stu["total_collected"]),
                    "total_outstanding": float(stu["total_outstanding"]),
                    "upcoming_payments": stu["upcoming_due"],
                    "overdue_payments": stu["overdue"],
                    "failed_workflows": logs["failed"],
                    "pending_receipts": pending_receipts,
                    "pending_invoices": pending_receipts,
                    "pending_verifications": pffs_counts["pending_verification"] or 0,
                    "decreased_fee_alerts": pffs_counts["decreased_fee"] or 0,
                    "pending_consent_count": pending_consent_count,
                    "test_records_excluded": test_count,
                },
                "todays_tasks": {
                    "pending_payments": stu["pending_payments_count"],
                    "pending_receipts": pending_receipts,
                    "pending_verifications": pffs_counts["pending_verification"] or 0,
                    "pending_whatsapp_consent": pending_consent_count,
                    "admissions_attention": stu["onboarding_attention"],
                    "failed_operations": logs["failed"],
                },
                "charts": {
                    "monthly": monthly,
                },
                "integration_modes": {
                    "geniecampus": settings.geniecampus_mode,
                    "payment_sync_enabled": settings.geniecampus_payment_sync_enabled,
                    "payment_test_only": settings.geniecampus_payment_test_only,
                    "documind": settings.documind_mode,
                    "documind_mock": settings.documind_academy_mock_mode,
                    "whatsapp": settings.whatsapp_mode,
                    "whatsapp_send_enabled": settings.whatsapp_send_enabled,
                    "test_mode": settings.test_mode,
                },
                "sync_state": get_payment_sync_state(),
                "students": students,
                "upcoming_dues": upcoming_dues,
                "pending_verifications": pending_verifications,
                "payments": payments,
            }


@router.get("/demo/state", dependencies=[Depends(require_role("admin", "counselor"))])
async def get_demo_state_disabled(demo_run_id: Optional[str] = None):
    raise HTTPException(status_code=410, detail="Demo Mode endpoints are permanently disabled for staff.")


@router.post("/demo/trigger-n8n", dependencies=[Depends(require_role("admin", "counselor"))])
async def trigger_n8n_demo_disabled():
    raise HTTPException(status_code=410, detail="Demo Mode endpoints are permanently disabled for staff.")


@router.post("/logs/{log_id}/retry", dependencies=[Depends(require_role("admin"))])
async def retry_failed_log(log_id: int, user: dict = Depends(require_role("admin"))):
    from services.payment_first_sync_service import is_historical_student
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, workflow_name, ia_number FROM automation_logs WHERE id = %s LIMIT 1", (log_id,))
            existing_log = cur.fetchone()
            if not existing_log:
                raise HTTPException(status_code=404, detail="Log entry not found")
            if existing_log.get("ia_number") and is_historical_student(existing_log["ia_number"]):
                raise HTTPException(status_code=403, detail=f"Historical student {existing_log['ia_number']} retry is permanently blocked.")
            cur.execute(
                """
                UPDATE automation_logs
                SET status = 'retrying', retry_count = retry_count + 1
                WHERE id = %s
                RETURNING id, workflow_name, ia_number, retry_count
                """,
                (log_id,),
            )
            row = cur.fetchone()
    _write_audit(user["username"], user["role"], "retry_workflow", f"log:{log_id}", details=row)
    return {"status": "retrying", "log": row}


# --- GenieCampus Read-Only Webhook Receiver & Lookups ---
@router.post("/webhooks/geniecampus")
async def receive_geniecampus_webhook(
    request: Request,
    x_intellekt_event_id: Optional[str] = Header(default=None),
    x_intellekt_timestamp: Optional[str] = Header(default=None),
    x_intellekt_signature: Optional[str] = Header(default=None),
):
    """
    Secure incoming webhook receiver for GenieCampus events.
    Verifies HMAC-SHA256(secret, timestamp + '.' + rawBody), timestamp freshness,
    rate limits, deduplicates by event_id, and performs downstream-only operations.
    """
    client_ip = request.client.host if request.client else "unknown"
    check_webhook_rate_limit(f"gc_webhook:{client_ip}")

    raw_bytes = await request.body()
    ok, reason = verify_geniecampus_webhook_signature(
        raw_bytes, x_intellekt_timestamp, x_intellekt_signature
    )
    if not ok:
        try:
            body_preview = mask_pii_payload(json.loads(raw_bytes.decode("utf-8")))
        except Exception:
            body_preview = {}
        ev_id = sanitize_text(x_intellekt_event_id or str(body_preview.get("event_id") or f"rejected-{int(datetime.now(timezone.utc).timestamp())}"))
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO geniecampus_webhook_events (
                        event_id, event_type, signature_verified, processing_status, payload_masked, error_message
                    )
                    VALUES (%s, %s, FALSE, 'rejected', %s::jsonb, %s)
                    ON CONFLICT (event_id) DO NOTHING
                    """,
                    (ev_id, str(body_preview.get("event_type") or "unknown"), json.dumps(body_preview, default=str), reason),
                )
        raise HTTPException(status_code=401, detail=reason)

    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc

    if x_intellekt_event_id and payload.get("event_id") and x_intellekt_event_id.strip() != str(payload["event_id"]).strip():
        raise HTTPException(status_code=422, detail="X-Intellekt-Event-Id header does not match payload event_id")

    if x_intellekt_event_id and not payload.get("event_id"):
        payload["event_id"] = x_intellekt_event_id

    try:
        return await process_geniecampus_webhook_event(
            payload,
            signature_verified=True,
            raw_bytes=raw_bytes,
            header_event_id=x_intellekt_event_id,
        )
    except ConflictingEventIdError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/geniecampus/students", dependencies=[Depends(require_api_key_or_user)])
async def geniecampus_lookup_student(student_id: Optional[str] = None, mobile: Optional[str] = None):
    if not student_id and not mobile:
        raise HTTPException(status_code=422, detail="Provide student_id or mobile")
    return await GenieCampusClient().lookup_student(student_id=student_id, mobile=mobile)


@router.get("/geniecampus/enquiries", dependencies=[Depends(require_api_key_or_user)])
async def geniecampus_lookup_enquiries_disabled():
    raise HTTPException(status_code=410, detail="Pre-payment enquiry lookup is permanently disabled.")


@router.get("/geniecampus/students/{student_id}/fees", dependencies=[Depends(require_api_key_or_user)])
async def geniecampus_lookup_fees(student_id: str):
    return await GenieCampusClient().lookup_fee_summary(student_id)


@router.get("/geniecampus/students/{student_id}/payments", dependencies=[Depends(require_api_key_or_user)])
async def geniecampus_lookup_payments(student_id: str):
    return await GenieCampusClient().lookup_payment_history(student_id)


# --- Meta WhatsApp Cloud API Webhooks & Outbox ---
@router.get("/webhooks/whatsapp")
async def verify_whatsapp_webhook_challenge(request: Request):
    from fastapi.responses import PlainTextResponse
    settings = get_settings()
    params = request.query_params
    mode = params.get("hub.mode")
    token = params.get("hub.verify_token")
    challenge = params.get("hub.challenge", "")
    expected_token = settings.whatsapp_webhook_verify_token or settings.whatsapp_verify_token
    if mode == "subscribe" and expected_token and token and token == expected_token:
        return PlainTextResponse(content=challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Webhook verification failed")


_OPT_OUT_TOKENS = {"STOP", "UNSUBSCRIBE", "OPTOUT", "OPT OUT", "STOP MESSAGES", "NO WHATSAPP"}
_RE_OPT_IN_EXACT = {"START", "OPT IN", "OPTIN", "OPT-IN", "RESUME"}
_OPT_IN_EXACT = {
    "YES", "Y", "AGREE", "CONSENT", "OPT IN", "OPTIN", "OPT-IN",
    "START", "CONFIRM", "ACCEPT", "I AGREE", "I CONSENT",
    "YES CONSENT", "YES I AGREE", "WHATSAPP CONSENT", "ALLOW WHATSAPP",
}
_NEGATIVE_WORDS_RE = re.compile(r"\b(NO|NOT|DONT|DON'T|DENY|CANCEL|REVOKE|DECLINE|STOP|UNSUBSCRIBE)\b")


def _extract_inbound_whatsapp_text(msg: dict) -> str:
    txt = ((msg.get("text") or {}).get("body") or "").strip()
    if txt:
        return txt
    btn = ((msg.get("button") or {}).get("text") or "").strip()
    if btn:
        return btn
    inter = ((msg.get("interactive") or {}).get("button_reply") or {}).get("title") or ""
    return str(inter).strip()


def _classify_inbound_whatsapp_consent(raw_text: str) -> tuple[str | None, bool]:
    """Return ('opt_out'|'opt_in'|None, is_explicit_reopt_in) from parent WhatsApp message."""
    cleaned = re.sub(r"[^\w\s-]", " ", (raw_text or "").upper())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None, False
    if cleaned in _OPT_OUT_TOKENS or re.search(r"\b(STOP|UNSUBSCRIBE|OPTOUT|OPT OUT)\b", cleaned):
        return "opt_out", False
    if _NEGATIVE_WORDS_RE.search(cleaned):
        return None, False
    if cleaned in _OPT_IN_EXACT:
        return "opt_in", cleaned in _RE_OPT_IN_EXACT
    has_consent_phrase = any(
        p in cleaned
        for p in ("CONSENT", "OPT IN", "OPT-IN", "OPTIN", "I AGREE", "GIVE CONSENT", "ALLOW WHATSAPP", "ADMISSION")
    )
    has_affirmative = bool(re.search(r"\b(YES|AGREE|CONSENT|CONFIRM|ACCEPT|ALLOW|OPT|INTELLEKT|RECEIVE)\b", cleaned))
    if has_consent_phrase and has_affirmative:
        is_reopt = bool(re.search(r"\b(OPT IN|OPTIN|OPT-IN|START|RESUME|CONSENT)\b", cleaned))
        return "opt_in", is_reopt
    return None, False


@router.post("/webhooks/whatsapp")
async def receive_whatsapp_webhook(
    request: Request,
    x_hub_signature_256: Optional[str] = Header(default=None),
):
    from api.security import mask_pii_payload, normalize_indian_phone, verify_meta_whatsapp_signature
    from services.payment_first_sync_service import dispatch_pending_whatsapp_after_consent, is_historical_phone

    client_ip = request.client.host if request.client else "unknown"
    check_webhook_rate_limit(f"wa_webhook:{client_ip}")

    raw_bytes = await request.body()
    ok, reason = verify_meta_whatsapp_signature(raw_bytes, x_hub_signature_256)
    if not ok:
        raise HTTPException(status_code=401, detail=reason)

    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc

    processed_statuses = 0
    processed_opt_outs = 0
    processed_opt_ins = 0
    opt_in_dispatch_ias: list[str] = []
    dispatched_students: list[dict] = []
    masked = mask_pii_payload(payload)

    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            val = change.get("value") or {}
            # 1. Delivery & read status updates
            for st in val.get("statuses") or []:
                wamid = st.get("id")
                status_val = st.get("status")
                ts_val = str(st.get("timestamp") or "")
                ev_key = f"st:{wamid}:{status_val}:{ts_val}"
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO whatsapp_webhook_events (event_key, wamid, status, raw_payload_masked) VALUES (%s, %s, %s, %s::jsonb) ON CONFLICT (event_key) DO NOTHING",
                            (ev_key, wamid, status_val, json.dumps(masked, default=str)),
                        )
                        if cur.rowcount > 0 and wamid and status_val:
                            mapped = {"sent": "api_accepted", "delivered": "delivered", "read": "read", "failed": "failed"}.get(status_val, status_val)
                            err_msg = None
                            if status_val == "failed":
                                errs = st.get("errors") or []
                                err_msg = json.dumps(errs)[:400] if errs else "Meta delivery failed"
                            cur.execute(
                                "UPDATE whatsapp_outbox SET status = %s, last_error = COALESCE(%s, last_error), updated_at = NOW() WHERE wamid = %s",
                                (mapped, err_msg, wamid),
                            )
                            processed_statuses += 1

            # 2. Incoming messages: opt-out keywords (STOP) and parent-initiated opt-in confirmations
            for msg in val.get("messages") or []:
                msg_id = msg.get("id")
                from_raw = msg.get("from", "")
                raw_text = _extract_inbound_whatsapp_text(msg)
                consent_action, is_reopt = _classify_inbound_whatsapp_consent(raw_text)
                ev_key = f"msg:{msg_id}"
                with get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO whatsapp_webhook_events (event_key, wamid, status, raw_payload_masked) VALUES (%s, %s, 'inbound', %s::jsonb) ON CONFLICT (event_key) DO NOTHING",
                            (ev_key, msg_id, json.dumps(masked, default=str)),
                        )
                        if cur.rowcount > 0 and consent_action == "opt_out" and from_raw:
                            try:
                                norm_phone = normalize_indian_phone(from_raw)
                            except ValueError:
                                norm_phone = f"+{from_raw.lstrip('+')}"
                            cur.execute(
                                """
                                INSERT INTO whatsapp_consent_records (phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at)
                                VALUES (%s, FALSE, TRUE, 'whatsapp_inbound_stop', NOW(), NOW())
                                ON CONFLICT (phone) DO UPDATE SET consent_granted = FALSE, opt_out = TRUE, consent_source = 'whatsapp_inbound_stop', updated_at = NOW()
                                """,
                                (norm_phone,),
                            )
                            cur.execute(
                                """
                                UPDATE students
                                SET whatsapp_consent = FALSE, updated_at = NOW()
                                WHERE RIGHT(REGEXP_REPLACE(COALESCE(parent_phone, ''), '[^0-9]', '', 'g'), 10)
                                    = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                                  AND COALESCE(is_historical, FALSE) = FALSE
                                """,
                                (norm_phone,),
                            )
                            processed_opt_outs += 1
                        elif cur.rowcount > 0 and consent_action == "opt_in" and from_raw:
                            try:
                                norm_phone = normalize_indian_phone(from_raw)
                            except ValueError:
                                norm_phone = f"+{from_raw.lstrip('+')}"
                            if is_historical_phone(norm_phone):
                                continue
                            cur.execute(
                                """
                                SELECT opt_out
                                FROM whatsapp_consent_records
                                WHERE RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10)
                                    = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                                LIMIT 1
                                """,
                                (norm_phone,),
                            )
                            prev_rec = cur.fetchone()
                            if prev_rec and prev_rec.get("opt_out") and not is_reopt:
                                continue
                            cur.execute(
                                """
                                INSERT INTO whatsapp_consent_records (phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at)
                                VALUES (%s, TRUE, FALSE, 'whatsapp_parent_inbound_opt_in', NOW(), NOW())
                                ON CONFLICT (phone) DO UPDATE SET
                                    consent_granted = TRUE,
                                    opt_out = FALSE,
                                    consent_source = 'whatsapp_parent_inbound_opt_in',
                                    consent_timestamp = NOW(),
                                    updated_at = NOW()
                                """,
                                (norm_phone,),
                            )
                            cur.execute(
                                """
                                UPDATE students s
                                SET whatsapp_consent = TRUE, updated_at = NOW()
                                WHERE RIGHT(REGEXP_REPLACE(COALESCE(s.parent_phone, ''), '[^0-9]', '', 'g'), 10)
                                    = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                                  AND s.demo_run_id IS NULL
                                  AND COALESCE(s.is_archived, FALSE) = FALSE
                                  AND COALESCE(s.is_historical, FALSE) = FALSE
                                  AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)
                                RETURNING s.ia_number
                                """,
                                (norm_phone,),
                            )
                            matched_rows = cur.fetchall()
                            for mr in matched_rows:
                                ia_m = mr["ia_number"]
                                if ia_m not in opt_in_dispatch_ias:
                                    opt_in_dispatch_ias.append(ia_m)
                            processed_opt_ins += 1

    for ia_num in opt_in_dispatch_ias:
        disp = await dispatch_pending_whatsapp_after_consent(ia_num)
        dispatched_students.append({"ia_number": ia_num, "status": disp.get("status") if isinstance(disp, dict) else str(disp)})

    return {
        "status": "ok",
        "statuses_processed": processed_statuses,
        "opt_outs_processed": processed_opt_outs,
        "opt_ins_processed": processed_opt_ins,
        "dispatched_students": dispatched_students,
    }


@router.post("/whatsapp/outbox/{outbox_id}/retry", dependencies=[Depends(require_role("admin", "accountant"))])
async def retry_whatsapp_outbox_item(outbox_id: str):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM whatsapp_outbox WHERE id = %s LIMIT 1", (outbox_id,))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Outbox item not found")
            if row["status"] in ("delivered", "read"):
                return {"status": "already_delivered", "outbox_id": outbox_id}
            cur.execute(
                "UPDATE whatsapp_outbox SET status = 'pending', retry_count = retry_count + 1, next_retry_at = NULL, updated_at = NOW() WHERE id = %s",
                (outbox_id,),
            )
    return {"status": "queued_for_retry", "outbox_id": outbox_id}


class WhatsAppSendTestIn(BaseModel):
    to_phone: str
    template_name: str = "enquiry_ack"
    body_params: list[str] = Field(default_factory=lambda: ["Test Parent", "Test Student", "Class 10 CBSE"])
    confirm_send: bool = False


@router.post("/whatsapp/send-test", dependencies=[Depends(require_role("admin"))])
async def send_whatsapp_test_message(body: WhatsAppSendTestIn, user: dict = Depends(require_role("admin"))):
    if not body.confirm_send:
        raise HTTPException(status_code=400, detail="Explicit administrator confirmation (confirm_send=true) is required.")
    wa = WhatsAppClient()
    res = await wa.send_template_message(
        to_phone=body.to_phone,
        template_name=body.template_name,
        body_params=body.body_params,
        consent_granted=True,
        idempotency_key=f"admin-test:{body.template_name}:{int(datetime.now(timezone.utc).timestamp())}",
    )
    _write_audit(user["username"], user["role"], "whatsapp_send_test", body.template_name, details={"status": res.get("status")})
    return res


@router.post("/webhooks/wati")
async def receive_wati_webhook(request: Request):
    """
    Receive WATI API v3 / v2 webhook events (incoming messages, delivery, read, and failure statuses).
    Kept completely separate from Meta WhatsApp Cloud API `/webhooks/whatsapp`.
    """
    from api.security import verify_wati_webhook_request
    from services.wati_webhook_service import (
        ConflictingWatiEventError,
        process_wati_webhook_event,
        record_rejected_wati_webhook,
    )

    client_ip = request.client.host if request.client else "unknown"
    check_webhook_rate_limit(f"wati_webhook:{client_ip}")

    raw_bytes = await request.body()
    ok, auth_method, reason = verify_wati_webhook_request(request, raw_bytes)
    if not ok:
        record_rejected_wati_webhook(raw_bytes, auth_method, reason)
        raise HTTPException(status_code=401, detail=reason)

    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc

    try:
        return await process_wati_webhook_event(
            payload,
            raw_bytes=raw_bytes,
            auth_method=auth_method,
        )
    except ConflictingWatiEventError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class WatiSandboxTestIn(BaseModel):
    to_phone: str
    text: str = "Intellekt Academy WATI Sandbox verification message"
    confirm_send: bool = False


@router.post("/wati/sandbox-test", dependencies=[Depends(require_role("admin"))])
async def send_wati_sandbox_test(body: WatiSandboxTestIn, user: dict = Depends(require_role("admin"))):
    """Admin-only controlled WATI v3 Sandbox send gated by WHATSAPP_SEND_ENABLED and authorized test allowlist."""
    if not body.confirm_send:
        raise HTTPException(status_code=400, detail="Explicit administrator confirmation (confirm_send=true) is required.")
    from integrations.wati import WatiClient
    from services.payment_first_sync_service import is_historical_phone

    if is_historical_phone(body.to_phone):
        raise HTTPException(
            status_code=403,
            detail="Blocked by historical student protection: phone belongs to a historical student.",
        )

    wati = WatiClient()
    res = await wati.send_sandbox_text_message(
        to_phone=body.to_phone,
        text=body.text,
        consent_granted=True,
        idempotency_key=f"wati-admin-test:{int(datetime.now(timezone.utc).timestamp())}",
    )
    _write_audit(user["username"], user["role"], "wati_sandbox_test", "sandbox_session_text", details={"status": res.get("status")})
    return res


class ContactSyncIn(BaseModel):
    name: str
    phone: str
    enquiry_id: Optional[str] = None
    ia_number: Optional[str] = None


@router.post("/contacts/sync", dependencies=[Depends(require_api_key_or_user)])
async def sync_contact_to_google_contacts(body: ContactSyncIn):
    from integrations.google_contacts import GoogleContactsClient
    from services.payment_first_sync_service import is_historical_student

    check_id = body.ia_number or body.enquiry_id
    if check_id and is_historical_student(check_id):
        raise HTTPException(
            status_code=403,
            detail="Blocked by historical student protection: cannot create/modify Google Contacts for historical students.",
        )
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT s.ia_number FROM students s
                WHERE RIGHT(REGEXP_REPLACE(s.parent_phone, '[^0-9]', '', 'g'), 10)
                    = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                  AND (
                      s.is_historical = TRUE
                      OR EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)
                  )
                LIMIT 1
                """,
                (body.phone,),
            )
            if cur.fetchone():
                raise HTTPException(
                    status_code=403,
                    detail="Blocked by historical student protection: phone belongs to a historical student.",
                )
    return await GoogleContactsClient().sync_contact(
        name=body.name,
        raw_phone=body.phone,
        enquiry_id=body.enquiry_id,
    )


@router.get("/enquiries/railway-sync-status", dependencies=[Depends(require_api_key_or_user)])
async def get_railway_enquiry_sync_status_disabled():
    raise HTTPException(status_code=410, detail="Old enquiry polling is permanently disabled.")


@router.get("/payments/railway-sync-status", dependencies=[Depends(require_api_key_or_user)])
async def get_payment_first_sync_status():
    from services.payment_first_sync_service import get_payment_sync_state
    settings = get_settings()
    return {
        "sync_enabled": settings.geniecampus_payment_sync_enabled,
        "test_only": settings.geniecampus_payment_test_only,
        "poll_interval_seconds": settings.geniecampus_payment_sync_interval_seconds,
        "state": get_payment_sync_state(),
    }
