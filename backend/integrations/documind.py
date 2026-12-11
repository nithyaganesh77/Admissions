"""
DocuMind AI Academy Integration Adapter.
Verified against https://automation-website-pyp9.onrender.com/openapi.json:
  - POST /api/v1/integrations/academy/payments
  - GET  /api/v1/integrations/academy/students/{ia_admission_number}/history
  - GET  /api/v1/integrations/academy/documents/{document_id}/pdf
  - GET  /api/v1/integrations/academy/dashboard
  - GET  /api/v1/integrations/academy/config
Auth: X-API-Key header + Idempotency-Key header.
"""
import asyncio
import httpx
from api.config import get_settings


class DocuMindClient:
    def __init__(self):
        self.settings = get_settings()
        self.base_url = self.settings.documind_api_base_url.rstrip("/")

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        if not self.settings.documind_academy_api_key:
            raise RuntimeError("DOCUMIND_ACADEMY_API_KEY is not configured")
        headers = {
            "X-API-Key": self.settings.documind_academy_api_key,
            "Content-Type": "application/json",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    async def _request_with_retry(
        self, method: str, path: str, json_body: dict | None = None, idempotency_key: str | None = None
    ) -> httpx.Response:
        url = f"{self.base_url}{path}"
        headers = self._headers(idempotency_key)
        last_exc: Exception | None = None

        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=90.0) as client:
                    resp = await client.request(method, url, json=json_body, headers=headers)
                if resp.status_code in (401, 403):
                    return resp
                if resp.status_code >= 500 and attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue
                return resp
            except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError) as exc:
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue
                raise
        if last_exc:
            raise last_exc
        raise RuntimeError("Unexpected DocuMind request failure")

    async def create_receipt(self, payload: dict) -> dict:
        mode = self.settings.documind_mode
        ia_number = payload.get("ia_number") or payload.get("roll_number") or ""
        roll_number = payload.get("roll_number") or ia_number
        auto_event_id = payload.get("automation_event_id")
        tx_ref = payload.get("transaction_ref") or payload.get("transaction_reference")
        idemp_key = str(payload.get("idempotency_key") or auto_event_id or tx_ref or "TX1")

        raw_doc_type = str(payload.get("document_type") or "").strip()
        if not raw_doc_type:
            raw_doc_type = "PAYMENT_ACKNOWLEDGEMENT" if auto_event_id and not tx_ref else "FEE_RECEIPT"

        is_synthetic = ia_number.upper().startswith((
            "IA-TEST", "IA-DUMMY", "IA-PR-", "PYTEST", "IA-HIST-",
            "IA-PDFTEST", "IA-NEWCUT", "IA-NOGRP", "IA-DEPLOY", "IA-SIM",
            "IA-POSTCUT", "IA-NEWFILT", "IA-PROF", "IA-RETRY", "IA-STAGE",
        ))
        is_real_prod_student = (not is_synthetic) and (not bool(self.settings.test_mode))

        if mode == "billing_queue":
            return {
                "mode": "billing_queue",
                "provider": "documind_ai",
                "queued": True,
                "document_type": raw_doc_type,
                "document_id": None,
                "receipt_number": None,
                "invoice_number": None,
                "receipt_pdf_url": None,
                "invoice_pdf_url": None,
            }

        if mode == "mock":
            if is_real_prod_student:
                raise RuntimeError(
                    "Stage 2 production DocuMind acknowledgements are disabled (DOCUMIND_MODE=mock); "
                    "refusing to treat mock document as production document."
                )
            short_ref = idemp_key[-4:] if len(idemp_key) >= 4 else idemp_key
            prefix = "DM-ACK" if raw_doc_type == "PAYMENT_ACKNOWLEDGEMENT" else "DM-TEST"
            receipt_no = f"{prefix}-{ia_number.replace('IA-', '')}-{short_ref}"
            pdf_url = f"/api/v1/receipts/{ia_number}/mock-pdf"
            return {
                "mode": "mock",
                "provider": "documind_ai",
                "queued": False,
                "document_type": raw_doc_type,
                "document_id": f"mock-{ia_number}-{short_ref}",
                "receipt_number": receipt_no,
                "invoice_number": receipt_no,
                "receipt_pdf_url": pdf_url,
                "invoice_pdf_url": pdf_url,
                "ia_number": ia_number,
                "roll_number": roll_number,
                "automation_event_id": auto_event_id,
                "amount_paid": payload.get("newly_detected_payment_amount") or payload.get("amount_paid"),
            }

        # remote_test or live -> call actual hosted DocuMind AI backend (never silent local mock!)
        documind_payload = {
            "academy_name": "Intellekt Academy",
            "student_name": payload["student_name"],
            "parent_name": payload.get("customer_name") or payload.get("parent_name"),
            "ia_admission_number": ia_number,
            "roll_number": roll_number,
            "class_board": payload.get("class_board"),
            "board": payload.get("board"),
            "class": payload.get("class") or payload.get("student_class"),
            "subjects": payload.get("subjects"),
            "academic_year": payload.get("academic_year"),
            "total_agreed_fee": float(payload["agreed_fee"]),
            "previously_paid_amount": (
                float(payload["previously_paid_amount"])
                if payload.get("previously_paid_amount") is not None
                else None
            ),
            "payment_amount": float(payload.get("newly_detected_payment_amount") or payload["amount_paid"]),
            "total_paid_amount": float(payload.get("cumulative_paid_amount") or payload["total_paid_amount"]),
            "remaining_balance": float(payload.get("pending_balance") if payload.get("pending_balance") is not None else payload["balance_fee"]),
            "payment_method": payload.get("payment_method"),
            "transaction_reference": tx_ref,
            "automation_event_id": auto_event_id,
            "installment_number": payload.get("installment_number"),
            "payment_date": payload.get("payment_date"),
            "payment_detection_timestamp": payload.get("payment_detection_timestamp"),
            "next_payment_due_date": payload.get("next_due_date"),
            "verification_status": payload.get("verification_status"),
            "document_type": raw_doc_type,
            "mock_mode": True if mode == "remote_test" else bool(self.settings.documind_academy_mock_mode),
        }
        use_mock = True if (mode == "remote_test" or is_synthetic) else bool(self.settings.documind_academy_mock_mode)
        if not is_synthetic:
            if is_real_prod_student and (use_mock or bool(self.settings.documind_academy_mock_mode)):
                raise RuntimeError("Refusing to send real student data to mock DocuMind billing.")
            if mode == "live" and not bool(self.settings.documind_production_ack_enabled):
                raise RuntimeError("Stage 2 production DocuMind acknowledgements are disabled (DOCUMIND_PRODUCTION_ACK_ENABLED=false).")

        doc_type = raw_doc_type
        if mode == "live" and doc_type in ("TAX_INVOICE", "FEE_RECEIPT") and not is_synthetic:
            # Stage 2 enables PAYMENT_ACKNOWLEDGEMENT only; official receipts & tax invoices remain disabled
            doc_type = "PAYMENT_ACKNOWLEDGEMENT"

        documind_payload["document_type"] = doc_type
        documind_payload["mock_mode"] = use_mock
        # Strip explicit None values cleanly so schema defaults/optional handling applies
        documind_payload = {k: v for k, v in documind_payload.items() if v is not None}

        resp = await self._request_with_retry(
            "POST",
            "/api/v1/integrations/academy/payments",
            json_body=documind_payload,
            idempotency_key=idemp_key,
        )
        resp.raise_for_status()
        data = resp.json()
        doc_id = data["document_id"]
        rec_no = data["invoice_number"]
        if is_real_prod_student and (data.get("mock_mode") is True or str(rec_no or "").upper().startswith(("MOCK-", "DM-TEST-", "TEST-"))):
            raise RuntimeError(
                f"DocuMind returned mock/test document ({rec_no}) for real production student {ia_number}; refusing to accept as production document."
            )
        proxy_pdf_url = f"/api/v1/receipts/documents/{doc_id}/pdf"

        return {
            "mode": mode,
            "provider": "documind_ai",
            "queued": False,
            "duplicate": data.get("duplicate", False),
            "mock_mode": data.get("mock_mode", True),
            "document_type": data.get("document_type", raw_doc_type),
            "document_id": doc_id,
            "receipt_number": rec_no,
            "invoice_number": rec_no,
            "receipt_pdf_url": proxy_pdf_url,
            "invoice_pdf_url": proxy_pdf_url,
            "remote_pdf_url": data.get("pdf_download_url"),
            "automation_event_id": data.get("automation_event_id"),
            "previously_paid_amount": data.get("previously_paid_amount"),
            "amount_paid": data.get("amount_paid"),
            "total_paid": data.get("total_paid"),
            "remaining_balance": data.get("remaining_balance"),
            "installment_number": data.get("installment_number"),
            "verification_status": data.get("verification_status"),
            "created_at": data.get("created_at"),
        }

    async def get_student_history(self, ia_number: str) -> dict:
        mock_q = "true" if (self.settings.documind_mode == "remote_test" or self.settings.documind_academy_mock_mode) else "false"
        resp = await self._request_with_retry(
            "GET",
            f"/api/v1/integrations/academy/students/{ia_number}/history?mock_mode={mock_q}",
        )
        resp.raise_for_status()
        return resp.json()

    async def get_dashboard(self) -> dict:
        mock_q = "true" if (self.settings.documind_mode == "remote_test" or self.settings.documind_academy_mock_mode) else "false"
        resp = await self._request_with_retry(
            "GET",
            f"/api/v1/integrations/academy/dashboard?mock_mode={mock_q}",
        )
        resp.raise_for_status()
        return resp.json()

    async def download_document_pdf(
        self,
        document_id: str,
        *,
        fallback_student: dict | None = None,
    ) -> bytes:
        if self.settings.documind_mode == "mock" or str(document_id or "").startswith("mock-"):
            from services.mock_pdf import generate_mock_invoice_pdf

            stu = fallback_student or {}
            return generate_mock_invoice_pdf(
                invoice_number=str(stu.get("receipt_no") or document_id or "MOCK-ACK"),
                ia_number=str(stu.get("ia_number") or "IA-MOCK"),
                student_name=str(stu.get("student_name") or "Student"),
                parent_name=str(stu.get("parent_name") or "Parent"),
                agreed_fee=float(stu.get("agreed_fee") or 0),
                amount_paid=float(stu.get("amount_paid") or 0),
                balance_fee=float(stu.get("balance_fee") or 0),
                payment_date=str(stu.get("payment_date") or "Today"),
            )
        resp = await self._request_with_retry(
            "GET",
            f"/api/v1/integrations/academy/documents/{document_id}/pdf",
        )
        resp.raise_for_status()
        return resp.content
