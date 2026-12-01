import hashlib
import json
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
    get_due_reminders,
    record_subsequent_installment,
)
from services.billing_queue_service import retry_billing_queue_item, retry_due_billing_items
from services.enquiry_service import (
    list_pending_followups,
    mark_followup_reminded,
    process_enquiry,
    update_enquiry_status,
)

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


# --- Enquiry Endpoints ---
@router.post("/enquiries", dependencies=[Depends(require_api_key)])
async def create_or_update_enquiry(body: EnquiryIn):
    try:
        result = process_enquiry(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    settings = get_settings()
    result["geniecampus"] = {
        "mode": settings.geniecampus_mode,
        "read_only": True,
        "status": "skipped_read_only",
        "detail": "GenieCampus is authoritative; outbound enquiry writes are disabled.",
    }
    return result


@router.get("/enquiries/followups", dependencies=[Depends(require_api_key_or_user)])
async def get_followups():
    return {"followups": list_pending_followups()}


@router.patch("/enquiries/{enquiry_id}/status", dependencies=[Depends(require_api_key_or_user)])
async def patch_enquiry_status(enquiry_id: str, body: EnquiryStatusUpdateIn):
    try:
        return update_enquiry_status(
            enquiry_id=enquiry_id,
            followup_status=body.followup_status,
            next_followup_at=body.next_followup_at,
            assigned_counselor=body.assigned_counselor,
            notes=body.notes,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/enquiries/followups/{enquiry_id}/mark-reminded", dependencies=[Depends(require_api_key)])
async def mark_enquiry_reminded(enquiry_id: str):
    mark_followup_reminded(enquiry_id)
    return {"status": "marked_reminded", "enquiry_id": enquiry_id}


@router.get("/groups/lookup", dependencies=[Depends(require_api_key_or_user)])
async def lookup_batch_group(class_grade: str, board: str):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT class_grade, board, whatsapp_group_jid, group_invite_link
                FROM group_directory
                WHERE LOWER(class_grade) = LOWER(%s) AND LOWER(board) = LOWER(%s) AND active = TRUE
                LIMIT 1
                """,
                (class_grade, board),
            )
            row = cur.fetchone()
            if not row:
                return {"found": False, "class_grade": class_grade, "board": board, "group_invite_link": None}
            return {"found": True, **row}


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


# --- Fee Reminders ---
@router.get("/reminders/due", dependencies=[Depends(require_api_key)])
async def fetch_due_reminders():
    settings = get_settings()
    due = get_due_reminders(settings.reminder_days_before_due, settings.reminder_overdue_interval_days)
    return {"count": len(due), "students": due}


@router.post("/reminders/{ia_number}/mark-sent", dependencies=[Depends(require_api_key)])
async def mark_reminder_sent(ia_number: str, reminder_type: str):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE students SET last_reminder_sent_at = NOW(), last_reminder_type = %s WHERE ia_number = %s",
                (reminder_type, ia_number),
            )
    return {"status": "marked", "ia_number": ia_number}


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
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*) AS total,
                       COUNT(*) FILTER (WHERE enquiry_date::date = CURRENT_DATE) AS todays,
                       COUNT(*) FILTER (WHERE followup_status IN ('New', 'Follow-up', 'Interested')) AS pending,
                       COUNT(*) FILTER (WHERE followup_status = 'Pending payment') AS pending_adm,
                       COUNT(*) FILTER (WHERE followup_status = 'Converted') AS converted
                FROM enquiries
                WHERE demo_run_id IS NULL
                """
            )
            enq = cur.fetchone()
            cur.execute(
                """
                SELECT COUNT(*) AS confirmed,
                       COALESCE(SUM(paid_amount), 0) AS total_collected,
                       COALESCE(SUM(balance_fee), 0) AS total_outstanding,
                       COUNT(*) FILTER (WHERE balance_fee > 0 AND next_due_date >= CURRENT_DATE AND next_due_date <= CURRENT_DATE + INTERVAL '30 days') AS upcoming_due,
                       COUNT(*) FILTER (WHERE balance_fee > 0 AND next_due_date < CURRENT_DATE) AS overdue,
                       COUNT(*) FILTER (WHERE gimbooks_invoice_no IS NULL) AS pending_inv_students,
                       COUNT(*) FILTER (WHERE onboarding_status != 'Completed') AS onboarding_attention,
                       COUNT(*) FILTER (WHERE balance_fee > 0) AS pending_payments_count
                FROM students
                WHERE demo_run_id IS NULL
                """
            )
            stu = cur.fetchone()
            cur.execute("SELECT COUNT(*) AS failed FROM automation_logs WHERE status = 'error' AND demo_run_id IS NULL")
            logs = cur.fetchone()
            cur.execute(
                """
                SELECT ia_number, admission_date, student_name, parent_name, class_grade, board,
                       agreed_fee, paid_amount, balance_fee, payment_status, onboarding_status,
                       documind_document_id, documind_receipt_no, receipt_pdf_url,
                       gimbooks_invoice_no, next_due_date
                FROM students
                WHERE demo_run_id IS NULL
                ORDER BY created_at DESC
                LIMIT 200
                """
            )
            students = cur.fetchall()
            cur.execute(
                "SELECT id, workflow_name, ia_number, status, error_message, retry_count, created_at FROM automation_logs WHERE demo_run_id IS NULL ORDER BY created_at DESC LIMIT 100"
            )
            recent_logs = cur.fetchall()
            cur.execute(
                "SELECT ia_number, recipient_phone_masked, template_name, status, created_at FROM whatsapp_messages_log WHERE demo_run_id IS NULL ORDER BY created_at DESC LIMIT 100"
            )
            wa_logs = cur.fetchall()
            cur.execute(
                "SELECT ia_number, transaction_ref, installment_no, amount, payment_method, documind_document_id, documind_receipt_no, receipt_pdf_url, gimbooks_invoice_no, payment_date FROM payments WHERE demo_run_id IS NULL ORDER BY payment_date DESC LIMIT 200"
            )
            payments = [{**p, "amount": float(p["amount"])} for p in cur.fetchall()]
            cur.execute(
                """
                SELECT COUNT(*) AS pending_bq
                FROM billing_queue bq
                JOIN students s ON s.id = bq.student_id
                WHERE bq.status = 'Pending' AND s.demo_run_id IS NULL
                """
            )
            bq_count = cur.fetchone()["pending_bq"]
            pending_invoices = max(stu["pending_inv_students"], bq_count)

            if period == "yearly":
                cur.execute(
                    """
                    SELECT TO_CHAR(admission_date, 'YYYY') AS month,
                           COUNT(*) AS admissions,
                           COALESCE(SUM(paid_amount), 0)::float AS collected
                    FROM students
                    WHERE demo_run_id IS NULL
                    GROUP BY TO_CHAR(admission_date, 'YYYY')
                    ORDER BY 1 ASC
                    LIMIT 10
                    """
                )
            else:
                cur.execute(
                    """
                    SELECT TO_CHAR(admission_date, 'Mon YYYY') AS month,
                           COUNT(*) AS admissions,
                           COALESCE(SUM(paid_amount), 0)::float AS collected
                    FROM students
                    WHERE demo_run_id IS NULL
                    GROUP BY TO_CHAR(admission_date, 'Mon YYYY'), DATE_TRUNC('month', admission_date)
                    ORDER BY DATE_TRUNC('month', admission_date) ASC
                    LIMIT 12
                    """
                )
            monthly = cur.fetchall()
            settings = get_settings()
            return {
                "metrics": {
                    "total_enquiries": enq["total"],
                    "todays_enquiries": enq["todays"],
                    "pending_followups": enq["pending"],
                    "pending_admissions": enq["pending_adm"],
                    "confirmed_admissions": stu["confirmed"],
                    "total_students": stu["confirmed"],
                    "total_collected": float(stu["total_collected"]),
                    "total_outstanding": float(stu["total_outstanding"]),
                    "upcoming_payments": stu["upcoming_due"],
                    "overdue_payments": stu["overdue"],
                    "failed_workflows": logs["failed"],
                    "pending_invoices": pending_invoices,
                },
                "todays_tasks": {
                    "pending_followups": enq["pending"],
                    "pending_payments": stu["pending_payments_count"],
                    "pending_invoices": pending_invoices,
                    "admissions_attention": stu["onboarding_attention"],
                    "failed_operations": logs["failed"],
                },
                "charts": {
                    "monthly": monthly,
                    "funnel": [
                        {"stage": "Enquiries", "count": enq["total"]},
                        {"stage": "In Follow-up", "count": enq["pending"] + enq["pending_adm"] + enq["converted"]},
                        {"stage": "Converted", "count": enq["converted"]},
                        {"stage": "Confirmed", "count": stu["confirmed"]},
                    ],
                },
                "integration_modes": {
                    "geniecampus": settings.geniecampus_mode,
                    "documind": settings.documind_mode,
                    "google_sheets": settings.google_sheets_mode,
                    "whatsapp": settings.whatsapp_mode,
                    "unofficial_wa_enabled": settings.enable_unofficial_wa,
                    "test_mode": settings.test_mode,
                },
                "students": students,
                "payments": payments,
                "automation_logs": recent_logs,
                "whatsapp_logs": wa_logs,
            }


@router.get("/demo/state", dependencies=[Depends(require_role("admin", "counselor"))])
async def get_demo_state(demo_run_id: Optional[str] = None):
    """Return isolated PostgreSQL state for the selected demonstration run."""
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            if demo_run_id:
                cur.execute(
                    "SELECT id, student_name, parent_name, parent_phone, class_grade, board, enquiry_source, followup_status, next_followup_at, whatsapp_consent, demo_run_id, updated_at FROM enquiries WHERE demo_run_id = %s ORDER BY updated_at DESC LIMIT 20",
                    (demo_run_id,),
                )
                enquiries = [{**r, "id": str(r["id"])} for r in cur.fetchall()]
                cur.execute(
                    "SELECT id, ia_number, admission_date, student_name, parent_name, class_grade, board, agreed_fee, paid_amount, balance_fee, total_terms, next_due_date, payment_status, onboarding_status, documind_document_id, documind_receipt_no, receipt_pdf_url, gimbooks_invoice_no, invoice_pdf_url, account_activated, demo_run_id FROM students WHERE demo_run_id = %s ORDER BY created_at DESC LIMIT 20",
                    (demo_run_id,),
                )
                students = [{**r, "id": str(r["id"])} for r in cur.fetchall()]
                cur.execute(
                    "SELECT tab_name, row_key, row_data, demo_run_id, updated_at FROM mock_sheets_rows WHERE demo_run_id = %s ORDER BY updated_at DESC LIMIT 50",
                    (demo_run_id,),
                )
                sheets_rows = cur.fetchall()
                cur.execute(
                    "SELECT ia_number, recipient_phone_masked, template_name, message_type, status, demo_run_id, created_at FROM whatsapp_messages_log WHERE demo_run_id = %s ORDER BY created_at DESC LIMIT 30",
                    (demo_run_id,),
                )
                wa_msgs = cur.fetchall()
                cur.execute(
                    "SELECT id, workflow_name, ia_number, status, error_message, retry_count, demo_run_id, created_at FROM automation_logs WHERE demo_run_id = %s ORDER BY created_at DESC LIMIT 30",
                    (demo_run_id,),
                )
                logs = cur.fetchall()
            else:
                cur.execute(
                    "SELECT id, student_name, parent_name, parent_phone, class_grade, board, enquiry_source, followup_status, next_followup_at, whatsapp_consent, demo_run_id, updated_at FROM enquiries WHERE demo_run_id IS NOT NULL ORDER BY updated_at DESC LIMIT 20"
                )
                enquiries = [{**r, "id": str(r["id"])} for r in cur.fetchall()]
                cur.execute(
                    "SELECT id, ia_number, admission_date, student_name, parent_name, class_grade, board, agreed_fee, paid_amount, balance_fee, total_terms, next_due_date, payment_status, onboarding_status, documind_document_id, documind_receipt_no, receipt_pdf_url, gimbooks_invoice_no, invoice_pdf_url, account_activated, demo_run_id FROM students WHERE demo_run_id IS NOT NULL ORDER BY created_at DESC LIMIT 20"
                )
                students = [{**r, "id": str(r["id"])} for r in cur.fetchall()]
                cur.execute(
                    "SELECT tab_name, row_key, row_data, demo_run_id, updated_at FROM mock_sheets_rows WHERE demo_run_id IS NOT NULL ORDER BY updated_at DESC LIMIT 50"
                )
                sheets_rows = cur.fetchall()
                cur.execute(
                    "SELECT ia_number, recipient_phone_masked, template_name, message_type, status, demo_run_id, created_at FROM whatsapp_messages_log WHERE demo_run_id IS NOT NULL ORDER BY created_at DESC LIMIT 30"
                )
                wa_msgs = cur.fetchall()
                cur.execute(
                    "SELECT id, workflow_name, ia_number, status, error_message, retry_count, demo_run_id, created_at FROM automation_logs WHERE demo_run_id IS NOT NULL ORDER BY created_at DESC LIMIT 30"
                )
                logs = cur.fetchall()

            return {
                "demo_run_id": demo_run_id,
                "enquiries": enquiries,
                "students": students,
                "sheets_rows": sheets_rows,
                "whatsapp_messages": wa_msgs,
                "automation_logs": logs,
            }


@router.post("/demo/trigger-n8n", dependencies=[Depends(require_role("admin", "counselor"))])
async def trigger_n8n_demo(body: DemoTriggerIn):
    """Forward a Demo Mode action to the active n8n webhook."""
    import httpx
    settings = get_settings()
    if not settings.test_mode:
        raise HTTPException(status_code=403, detail="Demo triggers are only allowed in TEST_MODE=true")
    path = body.webhook_path.lstrip("/")
    url = f"{settings.n8n_internal_url}/webhook/{path}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=body.payload)
        try:
            data = resp.json()
        except Exception:
            data = {"raw": resp.text}
        return {"status_code": resp.status_code, "n8n_url": url, "response": data}


@router.post("/logs/{log_id}/retry", dependencies=[Depends(require_role("admin"))])
async def retry_failed_log(log_id: int, user: dict = Depends(require_role("admin"))):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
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
            if not row:
                raise HTTPException(status_code=404, detail="Log entry not found")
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
async def geniecampus_lookup_enquiries(
    enquiry_id: Optional[str] = None,
    q: Optional[str] = None,
    status_filter: Optional[str] = None,
    mobile: Optional[str] = None,
    limit: int = 20,
):
    return await GenieCampusClient().lookup_enquiry(
        enquiry_id=enquiry_id, q=q, status=status_filter, mobile=mobile, limit=limit
    )


@router.get("/geniecampus/students/{student_id}/fees", dependencies=[Depends(require_api_key_or_user)])
async def geniecampus_lookup_fees(student_id: str):
    return await GenieCampusClient().lookup_fee_summary(student_id)


@router.get("/geniecampus/students/{student_id}/payments", dependencies=[Depends(require_api_key_or_user)])
async def geniecampus_lookup_payments(student_id: str):
    return await GenieCampusClient().lookup_payment_history(student_id)
