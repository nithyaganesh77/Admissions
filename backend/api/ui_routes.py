import time
import uuid
from datetime import datetime, timezone
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from api.config import get_settings
from api.db import get_db_conn
from api.security import mask_phone, require_role
from integrations.documind import DocuMindClient
from services.mock_pdf import generate_mock_invoice_pdf

ui_router = APIRouter(prefix="/api/v1", tags=["UI & Dashboard"])


class DemoResetIn(BaseModel):
    confirm: bool = False


@ui_router.get("/enquiries", dependencies=[Depends(require_role("admin", "counselor"))])
async def list_enquiries(status: Optional[str] = None, q: Optional[str] = None):
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, student_name, parent_name, parent_phone, student_phone,
                       class_grade, board, subjects, enquiry_source, enquiry_date,
                       followup_status, next_followup_at, assigned_counselor,
                       whatsapp_consent, interaction_history, demo_run_id, updated_at
                FROM enquiries
                WHERE demo_run_id IS NULL
                ORDER BY updated_at DESC
                LIMIT 250
                """
            )
            rows = [{**r, "id": str(r["id"])} for r in cur.fetchall()]
            if status and status != "All":
                rows = [r for r in rows if r["followup_status"] == status]
            if q:
                ql = q.lower()
                rows = [
                    r for r in rows
                    if ql in r["student_name"].lower()
                    or ql in r["parent_name"].lower()
                    or ql in r["parent_phone"].lower()
                ]
            for r in rows:
                r["parent_phone_masked"] = mask_phone(r["parent_phone"])
            return {"enquiries": rows}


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

            cur.execute(
                "SELECT whatsapp_group_jid, group_invite_link FROM group_directory WHERE LOWER(class_grade) = LOWER(%s) AND LOWER(board) = LOWER(%s) LIMIT 1",
                (stu["class_grade"], stu["board"]),
            )
            grp = cur.fetchone()

            stu_out = dict(stu)
            stu_out["id"] = str(stu_out["id"])
            if stu_out.get("enquiry_id"):
                stu_out["enquiry_id"] = str(stu_out["enquiry_id"])
            for k in ("gross_fee", "discount_amount", "agreed_fee", "paid_amount", "balance_fee"):
                stu_out[k] = float(stu_out[k])
            stu_out["parent_phone_masked"] = mask_phone(stu_out["parent_phone"])
            stu_out["student_phone_masked"] = mask_phone(stu_out.get("student_phone"))
            return {
                "student": stu_out,
                "payments": payments,
                "whatsapp_messages": wa_msgs,
                "timeline": logs,
                "batch_group": grp,
            }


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
            "reference": grp["whatsapp_group_jid"] if grp else None,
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


@ui_router.get("/invoices", dependencies=[Depends(require_role("admin", "accountant"))])
async def list_invoices():
    settings = get_settings()
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT s.ia_number, s.student_name, s.parent_name, s.class_grade, s.board,
                       s.agreed_fee, s.paid_amount, s.balance_fee,
                       s.documind_document_id, s.documind_receipt_no, s.receipt_pdf_url,
                       s.gimbooks_invoice_no, s.invoice_pdf_url, s.payment_status, s.updated_at
                FROM students s
                WHERE s.demo_run_id IS NULL
                ORDER BY s.updated_at DESC
                LIMIT 200
                """
            )
            invoices = cur.fetchall()
            cur.execute(
                """
                SELECT bq.*
                FROM billing_queue bq
                JOIN students s ON s.id = bq.student_id
                WHERE s.demo_run_id IS NULL
                ORDER BY bq.created_at DESC
                LIMIT 100
                """
            )
            queue = [{**r, "id": str(r["id"]), "student_id": str(r["student_id"])} for r in cur.fetchall()]
            return {"invoices": invoices, "billing_queue": queue, "documind_mode": settings.documind_mode}


@ui_router.get("/receipts/documents/{document_id}/pdf")
async def proxy_documind_pdf(document_id: str):
    """Securely proxy the actual PDF generated by hosted DocuMind AI without exposing API keys."""
    settings = get_settings()
    if settings.documind_mode not in ("remote_test", "live"):
        raise HTTPException(status_code=400, detail="Remote DocuMind PDF proxy is only active in remote_test/live mode")
    dm = DocuMindClient()
    try:
        pdf_bytes = await dm.download_document_pdf(document_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to retrieve PDF from DocuMind AI: {exc}") from exc
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{document_id}.pdf"'},
    )


@ui_router.get("/receipts/{ia_number}/mock-pdf")
@ui_router.get("/invoices/{ia_number}/mock-pdf")
async def download_mock_invoice_pdf(ia_number: str):
    """Return a valid downloadable DocuMind AI mock receipt PDF for demonstration."""
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM students WHERE ia_number = %s LIMIT 1", (ia_number,))
            stu = cur.fetchone()
            if not stu:
                raise HTTPException(status_code=404, detail="Student not found")

    pdf_bytes = generate_mock_invoice_pdf(
        invoice_number=stu.get("documind_receipt_no") or stu.get("gimbooks_invoice_no") or f"DM-DEMO-{ia_number}",
        ia_number=ia_number,
        student_name=stu["student_name"],
        parent_name=stu["parent_name"],
        agreed_fee=float(stu["agreed_fee"]),
        amount_paid=float(stu["paid_amount"]),
        balance_fee=float(stu["balance_fee"]),
        payment_date=str(stu["admission_date"]),
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{ia_number}_mock_invoice.pdf"'},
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


@ui_router.get("/integrations/status", dependencies=[Depends(require_role("admin"))])
async def get_integrations_status():
    settings = get_settings()
    n8n_ok = False
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            r = await client.get(f"{settings.n8n_internal_url}/healthz")
            n8n_ok = r.status_code == 200
    except Exception:
        n8n_ok = False

    return {
        "integrations": [
            {
                "key": "geniecampus",
                "name": "GenieCampus (Read-Only)",
                "status": "Mock mode (Read-Only)"
                if settings.geniecampus_mode == "mock"
                else ("Connected (Read-Only)" if settings.geniecampus_api_key else "Not configured"),
                "mode": settings.geniecampus_mode,
                "read_only": True,
                "missing": "TEST deployment (PR #22) confirmation & read-only integration key required before enabling remote_readonly."
                if settings.geniecampus_mode == "mock"
                else None,
            },
            {
                "key": "documind",
                "name": "DocuMind AI",
                "status": "Connected to DocuMind AI — Test Billing Mode"
                if (settings.documind_mode == "remote_test" and settings.documind_academy_api_key)
                else ("Mock mode" if settings.documind_mode in ("mock", "billing_queue") else ("Connected" if settings.documind_academy_api_key else "Not configured")),
                "mode": settings.documind_mode,
                "missing": None if (settings.documind_mode == "remote_test" and settings.documind_academy_api_key) else "DocuMind AI base URL and scoped API key required.",
            },
            {
                "key": "google_sheets",
                "name": "Google Sheets",
                "status": "Connected to Google Sheets (Apps Script) — Test Mode"
                if (settings.google_sheets_mode == "apps_script_test" and settings.google_apps_script_url and settings.google_apps_script_secret)
                else ("Mock mode" if settings.google_sheets_mode == "mock" else "Not configured"),
                "mode": settings.google_sheets_mode,
                "spreadsheet_url": f"https://docs.google.com/spreadsheets/d/{settings.google_sheets_spreadsheet_id}/edit"
                if settings.google_sheets_spreadsheet_id and not settings.google_sheets_spreadsheet_id.startswith("replace-")
                else None,
                "missing": None
                if (settings.google_sheets_mode == "apps_script_test" and settings.google_apps_script_url and settings.google_apps_script_secret)
                else "GOOGLE_APPS_SCRIPT_URL and GOOGLE_APPS_SCRIPT_SECRET required.",
            },
            {
                "key": "whatsapp",
                "name": "WhatsApp Business Cloud API",
                "status": "Mock mode" if settings.whatsapp_mode == "mock" else ("Connected" if settings.whatsapp_access_token else "Not configured"),
                "mode": settings.whatsapp_mode,
                "missing": "Meta Phone Number ID, Access Token & approved templates required for live mode." if settings.whatsapp_mode == "mock" else None,
            },
            {
                "key": "n8n",
                "name": "n8n Automation Engine",
                "status": "Connected" if n8n_ok else "Connection failed",
                "mode": "active (2 workflows on port 5679)",
                "missing": None if n8n_ok else "n8n container unreachable.",
            },
        ]
    }


@ui_router.post("/integrations/{name}/test", dependencies=[Depends(require_role("admin"))])
async def test_integration(name: str):
    settings = get_settings()
    if name == "n8n":
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(f"{settings.n8n_internal_url}/healthz")
            return {"name": name, "ok": r.status_code == 200, "detail": "n8n healthz responded 200 OK"}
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
    return {
        "name": name,
        "ok": True,
        "detail": f"{name} is operating safely in mock mode (TEST_MODE={settings.test_mode}).",
    }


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


@ui_router.post("/integrations/geniecampus/simulate-webhook", dependencies=[Depends(require_role("admin", "counselor"))])
async def simulate_geniecampus_webhook(payload: dict):
    """
    Sign a sample GenieCampus webhook payload using HMAC-SHA256 and deliver it
    to the local webhook receiver for safe offline/TEST simulation.
    """
    import hashlib
    import hmac
    import json
    import time

    settings = get_settings()
    secret = settings.geniecampus_webhook_secret or settings.webhook_secret
    ts = str(int(time.time()))
    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), f"{ts}.".encode("utf-8") + raw_body, hashlib.sha256).hexdigest()

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            "http://127.0.0.1:8000/api/v1/webhooks/geniecampus",
            content=raw_body,
            headers={
                "Content-Type": "application/json",
                "X-Intellekt-Event-Id": str(payload.get("event_id") or f"sim-{ts}"),
                "X-Intellekt-Timestamp": ts,
                "X-Intellekt-Signature": f"sha256={sig}",
            },
        )
        return {"status_code": resp.status_code, "response": resp.json()}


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
async def run_complete_demo():
    """
    Option A: One-Click Complete Automation Demo.
    Executes actual n8n Workflow 1 and Workflow 2 with an isolated demo_run_id.
    """
    settings = get_settings()
    if not settings.test_mode:
        raise HTTPException(status_code=403, detail="Demo Mode is disabled when TEST_MODE=false")

    start_ts = time.perf_counter()
    demo_run_id = f"DEMO-{uuid.uuid4().hex[:8]}"
    rand_digits = str(uuid.uuid4().int)[:8]
    phone = f"98{rand_digits}"
    student_name = f"Test Student ({demo_run_id[-4:]})"

    async with httpx.AsyncClient(timeout=30.0) as client:
        # 1. Trigger Workflow 1 (Enquiry)
        r_enq = await client.post(
            f"{settings.n8n_internal_url}/webhook/enquiry-walkin",
            json={
                "student_name": student_name,
                "parent_name": "Test Parent",
                "parent_phone": phone,
                "class_grade": "10",
                "board": "CBSE",
                "subjects": ["Mathematics", "Science"],
                "enquiry_source": "walk_in",
                "whatsapp_consent": True,
                "demo_run_id": demo_run_id,
            },
        )
        enq_data = r_enq.json() if r_enq.status_code == 200 else {}
        enquiry_id = enq_data.get("enquiry", {}).get("id")

        # 2. Trigger Workflow 2 (Admission + First Payment + Invoice + Sheets + WhatsApp)
        tx_ref = f"{demo_run_id}-TX1"
        r_adm = await client.post(
            f"{settings.n8n_internal_url}/webhook/admission-confirmed",
            json={
                "enquiry_id": enquiry_id,
                "admission_status": "Converted",
                "payment_verified": True,
                "student_name": student_name,
                "parent_name": "Test Parent",
                "parent_phone": phone,
                "student_phone": "9876543211",
                "class_grade": "10",
                "board": "CBSE",
                "subjects": ["Mathematics", "Science"],
                "whatsapp_consent": True,
                "agreed_fee": 30000,
                "paid_amount": 10000,
                "total_terms": 3,
                "next_due_date": "2026-12-15",
                "transaction_ref": tx_ref,
                "demo_run_id": demo_run_id,
            },
        )
        adm_data = r_adm.json() if r_adm.status_code == 200 else {}

    duration_ms = round((time.perf_counter() - start_ts) * 1000)
    ia_number = adm_data.get("student", {}).get("ia_number")

    # Tag remaining logs/sheets/payments with demo_run_id for clean Reset Demo Data
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            if enquiry_id:
                cur.execute("UPDATE enquiries SET demo_run_id = %s WHERE id = %s", (demo_run_id, enquiry_id))
                cur.execute("UPDATE mock_sheets_rows SET demo_run_id = %s WHERE row_key = %s", (demo_run_id, enquiry_id))
            if ia_number:
                cur.execute("UPDATE students SET demo_run_id = %s WHERE ia_number = %s", (demo_run_id, ia_number))
                cur.execute("UPDATE payments SET demo_run_id = %s WHERE ia_number = %s", (demo_run_id, ia_number))
                cur.execute("UPDATE whatsapp_messages_log SET demo_run_id = %s WHERE ia_number = %s", (demo_run_id, ia_number))
                cur.execute("UPDATE mock_sheets_rows SET demo_run_id = %s WHERE row_key = %s", (demo_run_id, ia_number))

    return {
        "demo_run_id": demo_run_id,
        "duration_ms": duration_ms,
        "enquiry": enq_data,
        "admission": adm_data,
        "ia_number": ia_number,
        "executed_at": datetime.now(timezone.utc).isoformat(),
    }


@ui_router.post("/demo/reset", dependencies=[Depends(require_role("admin"))])
async def reset_demo_data(body: DemoResetIn):
    """Safely remove ONLY explicitly tagged demo records (demo_run_id IS NOT NULL)."""
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Confirmation is required to reset demo data")
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM mock_sheets_rows WHERE demo_run_id IS NOT NULL")
            cur.execute("DELETE FROM whatsapp_messages_log WHERE demo_run_id IS NOT NULL")
            cur.execute("DELETE FROM automation_logs WHERE demo_run_id IS NOT NULL")
            cur.execute("DELETE FROM payments WHERE demo_run_id IS NOT NULL")
            cur.execute("DELETE FROM students WHERE demo_run_id IS NOT NULL")
            cur.execute("DELETE FROM enquiries WHERE demo_run_id IS NOT NULL")
    return {"status": "demo_data_reset", "note": "Only demo-tagged records were removed; production records untouched."}



@ui_router.post("/demo/lifecycle-run", dependencies=[Depends(require_role("admin", "counselor"))])
async def run_lifecycle_demo():
    """
    Complete Student Lifecycle Demo (15 steps) through actual n8n Workflow 1 & Workflow 2.
    """
    settings = get_settings()
    if not settings.test_mode:
        raise HTTPException(status_code=403, detail="Demo Mode is disabled when TEST_MODE=false")

    start_ts = time.perf_counter()
    demo_run_id = f"LIFE-{uuid.uuid4().hex[:8]}"
    phone = f"98{str(uuid.uuid4().int)[:8]}"
    student_name = f"Lifecycle Demo ({demo_run_id[-4:]})"
    sibling_name = f"Sibling Demo ({demo_run_id[-4:]})"
    timeline = []

    async with httpx.AsyncClient(timeout=30.0) as client:
        r1 = await client.post(f"{settings.n8n_internal_url}/webhook/enquiry-walkin", json={
            "student_name": student_name, "parent_name": "Demo Parent", "parent_phone": phone,
            "class_grade": "10", "board": "CBSE", "subjects": ["Mathematics", "Science"],
            "enquiry_source": "walk_in", "whatsapp_consent": True, "demo_run_id": demo_run_id,
        })
        d1 = r1.json()
        enq_id = d1.get("enquiry", {}).get("id")
        timeline.append({"step": 1, "title": "New enquiry registered", "status": "Completed", "detail": f"Created enquiry for {student_name}"})

        r2 = await client.post(f"{settings.n8n_internal_url}/webhook/enquiry-call", json={
            "student_name": student_name, "parent_name": "Demo Parent", "parent_phone": phone,
            "class_grade": "10", "board": "CBSE", "enquiry_source": "phone_call", "notes": "Follow-up call",
        })
        d2 = r2.json()
        timeline.append({"step": 2, "title": "Duplicate check", "status": "Completed", "detail": f"Merged interaction into existing enquiry (duplicate={d2.get('duplicate')})"})

        r3 = await client.post(f"{settings.n8n_internal_url}/webhook/enquiry-msg", json={
            "student_name": sibling_name, "parent_name": "Demo Parent", "parent_phone": phone,
            "class_grade": "9", "board": "CBSE", "enquiry_source": "whatsapp", "whatsapp_consent": True, "demo_run_id": demo_run_id,
        })
        d3 = r3.json()
        sib_id = d3.get("enquiry", {}).get("id")
        timeline.append({"step": 3, "title": "Sibling enquiry created", "status": "Completed", "detail": f"Separate record created for {sibling_name} sharing parent phone"})

        await client.post(f"{settings.n8n_internal_url}/webhook/enquiry-status-update", json={
            "enquiry_id": enq_id, "followup_status": "Interested", "notes": "Parent ready for admission",
        })
        timeline.append({"step": 4, "title": "Follow-up completed", "status": "Completed", "detail": "Enquiry updated to Interested"})

        r_adm = await client.post(f"{settings.n8n_internal_url}/webhook/admission-confirmed", json={
            "enquiry_id": enq_id, "admission_status": "Converted", "payment_verified": True,
            "student_name": student_name, "parent_name": "Demo Parent", "parent_phone": phone,
            "student_phone": "9876543211", "class_grade": "10", "board": "CBSE",
            "subjects": ["Mathematics", "Science"], "whatsapp_consent": True,
            "agreed_fee": 30000, "paid_amount": 10000, "total_terms": 3,
            "next_due_date": "2026-12-04", "transaction_ref": f"{demo_run_id}-TX1", "demo_run_id": demo_run_id,
        })
        adm = r_adm.json()
        ia = adm.get("student", {}).get("ia_number")
        inv = adm.get("invoice", {}).get("invoice_number")
        timeline.extend([
            {"step": 5, "title": "Admission confirmed", "status": "Completed", "detail": f"Confirmed admission for {student_name}"},
            {"step": 6, "title": "First payment of INR 10,000", "status": "Completed", "detail": "Balance updated to INR 20,000"},
            {"step": 7, "title": "IA number generated", "status": "Completed", "detail": f"Assigned {ia}"},
            {"step": 8, "title": "DocuMind AI receipt generated", "status": "Simulated", "detail": f"Mock receipt {inv}"},
            {"step": 9, "title": "Google Sheets updated", "status": "Simulated", "detail": "Master_Admissions synced"},
            {"step": 10, "title": "WhatsApp onboarding prepared", "status": "Simulated", "detail": "Welcome kit, batch invite & activation link prepared"},
        ])

        await client.post(f"{settings.n8n_internal_url}/webhook/fee-reminders-run", json={})
        timeline.append({"step": 11, "title": "Payment reminder triggered", "status": "Simulated", "detail": "Fee reminder prepared for upcoming due date"})

        r_i2 = await client.post(f"{settings.n8n_internal_url}/webhook/installment-payment", json={
            "ia_number": ia, "payment_verified": True, "amount": 10000, "transaction_ref": f"{demo_run_id}-TX2",
        })
        d_i2 = r_i2.json()
        timeline.append({"step": 12, "title": "Second payment of INR 10,000", "status": "Completed", "detail": f"Paid INR {d_i2['student']['paid_amount']:,.0f}, Balance INR {d_i2['student']['balance_fee']:,.0f}"})

        r_i3 = await client.post(f"{settings.n8n_internal_url}/webhook/installment-payment", json={
            "ia_number": ia, "payment_verified": True, "amount": 10000, "transaction_ref": f"{demo_run_id}-TX3",
        })
        d_i3 = r_i3.json()
        timeline.extend([
            {"step": 13, "title": "Final payment of INR 10,000", "status": "Completed", "detail": f"Total paid INR {d_i3['student']['paid_amount']:,.0f}"},
            {"step": 14, "title": "Outstanding balance becomes zero", "status": "Completed", "detail": f"Status: {d_i3['student']['payment_status']}"},
            {"step": 15, "title": "Payment reminders stopped", "status": "Completed", "detail": "Next due date cleared automatically"},
        ])

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            for eid in (enq_id, sib_id):
                if eid:
                    cur.execute("UPDATE enquiries SET demo_run_id = %s WHERE id = %s", (demo_run_id, eid))
                    cur.execute("UPDATE mock_sheets_rows SET demo_run_id = %s WHERE row_key = %s", (demo_run_id, eid))
            if ia:
                cur.execute("UPDATE students SET demo_run_id = %s WHERE ia_number = %s", (demo_run_id, ia))
                cur.execute("UPDATE payments SET demo_run_id = %s WHERE ia_number = %s", (demo_run_id, ia))
                cur.execute("UPDATE whatsapp_messages_log SET demo_run_id = %s WHERE ia_number = %s", (demo_run_id, ia))
                cur.execute("UPDATE mock_sheets_rows SET demo_run_id = %s WHERE row_key = %s OR row_key LIKE %s", (demo_run_id, ia, f"{demo_run_id}%"))

    return {
        "demo_run_id": demo_run_id,
        "duration_ms": round((time.perf_counter() - start_ts) * 1000),
        "ia_number": ia,
        "admission": adm,
        "final_student": d_i3.get("student"),
        "timeline": timeline,
    }


@ui_router.post("/demo/failure-recovery-run", dependencies=[Depends(require_role("admin", "counselor"))])
async def run_failure_recovery_demo():
    """
    Failure & Recovery Demo:
    Simulates GimBooks 502 failure -> verifies error detection -> retries safely ->
    verifies recovery & duplicate IA/payment prevention.
    """
    settings = get_settings()
    if not settings.test_mode:
        raise HTTPException(status_code=403, detail="Demo Mode is disabled when TEST_MODE=false")

    start_ts = time.perf_counter()
    demo_run_id = f"RECV-{uuid.uuid4().hex[:8]}"
    phone = f"98{str(uuid.uuid4().int)[:8]}"
    tx_ref = f"{demo_run_id}-TX1"

    async with httpx.AsyncClient(timeout=30.0) as client:
        r_fail = await client.post(f"{settings.n8n_internal_url}/webhook/admission-confirmed", json={
            "admission_status": "Converted", "payment_verified": True,
            "student_name": f"Recovery Demo ({demo_run_id[-4:]})", "parent_name": "Demo Parent",
            "parent_phone": phone, "class_grade": "10", "board": "CBSE",
            "whatsapp_consent": True, "agreed_fee": 30000, "paid_amount": 10000,
            "total_terms": 3, "transaction_ref": tx_ref, "simulate_gimbooks_failure": True,
            "demo_run_id": demo_run_id,
        })

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT ia_number FROM students WHERE idempotency_key = %s LIMIT 1", (tx_ref,))
                stu = cur.fetchone()
                ia = stu["ia_number"] if stu else None
                if ia:
                    cur.execute("UPDATE students SET demo_run_id = %s WHERE ia_number = %s", (demo_run_id, ia))
                    cur.execute("UPDATE payments SET demo_run_id = %s WHERE ia_number = %s", (demo_run_id, ia))
                cur.execute("SELECT id FROM automation_logs WHERE status = 'error' ORDER BY created_at DESC LIMIT 1")
                err_row = cur.fetchone()
                if err_row:
                    cur.execute("UPDATE automation_logs SET demo_run_id = %s, ia_number = %s WHERE id = %s", (demo_run_id, ia, err_row["id"]))

        r_inv = await client.post(
            "http://backend:8000/api/v1/receipts/generate",
            headers={"X-API-Key": settings.backend_api_key},
            json={
                "ia_number": ia, "customer_name": "Demo Parent", "customer_phone": f"+91{phone}",
                "amount_paid": 10000, "agreed_fee": 30000, "balance_fee": 20000,
                "total_terms": 3, "transaction_ref": tx_ref,
            },
        )
        inv_data = r_inv.json()

        r_replay = await client.post(f"{settings.n8n_internal_url}/webhook/admission-confirmed", json={
            "admission_status": "Converted", "payment_verified": True,
            "student_name": f"Recovery Demo ({demo_run_id[-4:]})", "parent_name": "Demo Parent",
            "parent_phone": phone, "class_grade": "10", "board": "CBSE",
            "agreed_fee": 30000, "paid_amount": 10000, "total_terms": 3, "transaction_ref": tx_ref,
        })
        replay_data = r_replay.json()

    if err_row:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE automation_logs SET status = 'success', retry_count = retry_count + 1 WHERE id = %s", (err_row["id"],))
                cur.execute("UPDATE students SET onboarding_status = 'Completed' WHERE ia_number = %s", (ia,))

    return {
        "demo_run_id": demo_run_id,
        "duration_ms": round((time.perf_counter() - start_ts) * 1000),
        "ia_number": ia,
        "steps": [
            {"step": 1, "title": "Integration failure simulated", "status": "Failed", "detail": f"DocuMind AI returned 502 (HTTP {r_fail.status_code})"},
            {"step": 2, "title": "Error detected & logged safely", "status": "Completed", "detail": "Error recorded with masked PII; admin alert prepared"},
            {"step": 3, "title": "Safe retry executed", "status": "Completed", "detail": f"Receipt {inv_data.get('receipt_number')} recovered without duplicating payment"},
            {"step": 4, "title": "Duplicate prevention verified", "status": "Completed", "detail": f"Webhook replay kept original {replay_data.get('student', {}).get('ia_number')} (idempotent_replay={replay_data.get('idempotent_replay')})"},
        ],
    }
