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
        ia_number = payload["ia_number"]
        tx_ref = payload.get("transaction_ref", "TX1")

        if mode == "billing_queue":
            return {
                "mode": "billing_queue",
                "provider": "documind_ai",
                "queued": True,
                "document_id": None,
                "receipt_number": None,
                "invoice_number": None,
                "receipt_pdf_url": None,
                "invoice_pdf_url": None,
            }

        if mode == "mock":
            short_ref = tx_ref[-4:] if len(tx_ref) >= 4 else tx_ref
            receipt_no = f"DM-TEST-{ia_number.replace('IA-', '')}-{short_ref}"
            pdf_url = f"/api/v1/receipts/{ia_number}/mock-pdf"
            return {
                "mode": "mock",
                "provider": "documind_ai",
                "queued": False,
                "document_id": f"mock-{ia_number}-{short_ref}",
                "receipt_number": receipt_no,
                "invoice_number": receipt_no,
                "receipt_pdf_url": pdf_url,
                "invoice_pdf_url": pdf_url,
                "ia_number": ia_number,
                "amount_paid": payload["amount_paid"],
            }

        # remote_test or live -> call actual hosted DocuMind AI backend (never silent local mock!)
        documind_payload = {
            "academy_name": "Intellekt Academy",
            "student_name": payload["student_name"],
            "parent_name": payload["customer_name"],
            "ia_admission_number": ia_number,
            "class_board": payload["class_board"],
            "total_agreed_fee": float(payload["agreed_fee"]),
            "payment_amount": float(payload["amount_paid"]),
            "total_paid_amount": float(payload["total_paid_amount"]),
            "remaining_balance": float(payload["balance_fee"]),
            "payment_method": payload.get("payment_method", "UPI"),
            "transaction_reference": tx_ref,
            "installment_number": int(payload.get("installment_number", 1)),
            "payment_date": payload["payment_date"],
            "next_payment_due_date": payload.get("next_due_date"),
            "document_type": "FEE_RECEIPT",
            "mock_mode": True if mode == "remote_test" else bool(self.settings.documind_academy_mock_mode),
        }

        resp = await self._request_with_retry(
            "POST",
            "/api/v1/integrations/academy/payments",
            json_body=documind_payload,
            idempotency_key=tx_ref,
        )
        resp.raise_for_status()
        data = resp.json()
        doc_id = data["document_id"]
        rec_no = data["invoice_number"]
        proxy_pdf_url = f"/api/v1/receipts/documents/{doc_id}/pdf"

        return {
            "mode": mode,
            "provider": "documind_ai",
            "queued": False,
            "duplicate": data.get("duplicate", False),
            "mock_mode": data.get("mock_mode", True),
            "document_id": doc_id,
            "receipt_number": rec_no,
            "invoice_number": rec_no,
            "receipt_pdf_url": proxy_pdf_url,
            "invoice_pdf_url": proxy_pdf_url,
            "remote_pdf_url": data.get("pdf_download_url"),
            "amount_paid": data.get("amount_paid"),
            "total_paid": data.get("total_paid"),
            "remaining_balance": data.get("remaining_balance"),
            "installment_number": data.get("installment_number"),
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

    async def download_document_pdf(self, document_id: str) -> bytes:
        resp = await self._request_with_retry(
            "GET",
            f"/api/v1/integrations/academy/documents/{document_id}/pdf",
        )
        resp.raise_for_status()
        return resp.content
