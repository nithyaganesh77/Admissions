from fastapi import APIRouter

mock_router = APIRouter(prefix="/mock", tags=["Mock External APIs"])


@mock_router.post("/geniecampus/enquiries")
async def mock_geniecampus_enquiry(payload: dict):
    return {"mode": "mock", "status": "synced", "lead_id": f"GC-{payload.get('id', 'NEW')}"}


@mock_router.patch("/geniecampus/students/{ia_number}")
async def mock_geniecampus_student(ia_number: str, payload: dict):
    return {"mode": "mock", "status": "updated", "ia_number": ia_number}


@mock_router.post("/documind/receipts")
async def mock_documind_receipt(payload: dict):
    ia = payload.get("ia_number", "IA-2026-0000")
    rec_no = f"DM-TEST-{ia.replace('IA-', '')}"
    return {
        "mode": "mock",
        "provider": "documind_ai",
        "receipt_number": rec_no,
        "invoice_number": rec_no,
        "receipt_pdf_url": f"/api/v1/receipts/{ia}/mock-pdf",
        "invoice_pdf_url": f"/api/v1/receipts/{ia}/mock-pdf",
        "ia_number": ia,
        "amount_paid": payload.get("amount_paid", 0),
    }


@mock_router.post("/whatsapp/messages")
async def mock_whatsapp_send(payload: dict):
    return {
        "messaging_product": "whatsapp",
        "mode": "mock",
        "messages": [{"id": "wamid.mock.1234567890"}],
    }
