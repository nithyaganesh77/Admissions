"""
GimBooks Integration Adapter.
Note: GimBooks does not publish open developer REST API documentation.
Supports three modes via GIMBOOKS_MODE:
  - 'mock': Deterministic test-mode invoice generation (default for testing)
  - 'billing_queue': Queues invoice in Billing_Queue for manual operator entry & resume
  - 'live': Calls configured GIMBOOKS_BASE_URL once vendor API access is provisioned
"""
import httpx
from api.config import get_settings


class GimBooksClient:
    def __init__(self):
        self.settings = get_settings()

    async def create_invoice(self, payload: dict) -> dict:
        mode = self.settings.gimbooks_mode
        ia_number = payload["ia_number"]
        tx_ref = payload.get("transaction_ref", "TX1")

        if mode == "billing_queue":
            return {
                "mode": "billing_queue",
                "queued": True,
                "invoice_number": None,
                "invoice_pdf_url": None,
            }

        if mode == "mock":
            short_ref = tx_ref[-4:] if len(tx_ref) >= 4 else tx_ref
            inv_no = f"GB-TEST-{ia_number.replace('IA-', '')}-{short_ref}"
            return {
                "mode": "mock",
                "queued": False,
                "invoice_number": inv_no,
                "invoice_pdf_url": f"/api/v1/invoices/{ia_number}/mock-pdf",
                "customer_name": payload["customer_name"],
                "amount_paid": payload["amount_paid"],
                "ia_number": ia_number,
            }

        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                f"{self.settings.gimbooks_base_url}/invoices",
                json=payload,
                headers={
                    "Authorization": f"Bearer {self.settings.gimbooks_api_key}",
                    "X-Idempotency-Key": f"{ia_number}-{tx_ref}",
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return {
                "mode": "live",
                "queued": False,
                "invoice_number": data.get("invoice_number"),
                "invoice_pdf_url": data.get("invoice_pdf_url"),
                "raw": data,
            }
