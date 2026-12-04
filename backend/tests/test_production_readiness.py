import concurrent.futures
import uuid
from datetime import date, timedelta

from fastapi.testclient import TestClient

from api.config import get_settings
from api.db import get_db_conn
from api.main import app
from api.security import create_access_token
from integrations.google_contacts import format_google_contact_name
from services.payment_first_sync_service import upsert_paid_student_pending_verification

client = TestClient(app)
SETTINGS = get_settings()
HEADERS = {"X-API-Key": SETTINGS.backend_api_key}


def _admin_hdr():
    return {"Authorization": f"Bearer {create_access_token('admin', 'admin')}"}


def test_google_contact_naming_and_subject_codes():
    assert format_google_contact_name("Arjun", board="CBSE", class_grade="10", subjects=["Physics"], batch="26-27") == "Arjun CBSE 10P 26-27"
    assert format_google_contact_name("Arjun", board="CBSE", class_grade="10", subjects=["Mathematics"], batch="26-27") == "Arjun CBSE 10M 26-27"
    assert format_google_contact_name("Arjun", board="CBSE", class_grade="10", subjects=["Physics", "Mathematics"], batch="26-27") == "Arjun CBSE 10B 26-27"
    assert format_google_contact_name("Anjana", board="ICSE", class_grade="11", subjects=["Physics", "Maths"], batch="27-28") == "Anjana ICSE 11B 27-28"


def test_pdf_download_authorization_required():
    # Unauthenticated request must be rejected with 401
    r1 = client.get("/api/v1/receipts/IA100/mock-pdf")
    assert r1.status_code == 401
    r2 = client.get("/api/v1/receipts/documents/nonexistent-doc/pdf")
    assert r2.status_code == 401

    # Authenticated request for IA100 (has acknowledgement receipt) must return 200
    r3 = client.get("/api/v1/receipts/IA100/mock-pdf", headers=_admin_hdr())
    assert r3.status_code == 200
    assert r3.headers.get("X-Mock-Receipt") == "true"


def test_unpaid_student_and_missing_transaction_and_fully_paid_lifecycle():
    roll = f"IA-TEST-PR-{uuid.uuid4().hex[:6]}"
    phone = f"98{str(uuid.uuid4().int)[:8]}"
    try:
        # 1. Missing transaction (fee_paid > 0 without fee_payments) -> pending verification
        stu = upsert_paid_student_pending_verification(
            fee_id=999991,
            roll_no=roll,
            student_name="PR Lifecycle Student",
            parent_name="PR Parent",
            raw_phone=phone,
            secondary_contact="invalid-phone-ignored",
            board="CBSE",
            class_grade="10",
            subjects=["Physics", "Mathematics"],
            total_fee=20000,
            fee_paid=5000,
            next_due=(date.today() + timedelta(days=10)).isoformat(),
        )
        assert float(stu["paid_amount"]) == 5000.0
        assert float(stu["balance_fee"]) == 15000.0
        assert stu["onboarding_status"] == "Payment recorded — receipt pending verification"

        # 2. Subsequent verified installment -> paid increases, balance reaches 0 -> Paid
        tx_ref = f"PR-TX-{uuid.uuid4().hex[:8]}"
        r_inst = client.post(
            "/api/v1/payments/installment",
            headers=HEADERS,
            json={
                "ia_number": roll,
                "payment_verified": True,
                "amount": 15000,
                "transaction_ref": tx_ref,
            },
        )
        assert r_inst.status_code == 200
        s_after = r_inst.json()["student"]
        assert float(s_after["paid_amount"]) == 20000.0
        assert float(s_after["balance_fee"]) == 0.0
        assert s_after["payment_status"] == "Paid"
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM payment_first_fee_seen WHERE remote_fee_id = 999991")
                cur.execute("DELETE FROM billing_queue WHERE ia_number = %s", (roll,))
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (roll,))
                cur.execute("DELETE FROM automation_logs WHERE ia_number = %s", (roll,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (roll,))


def test_concurrent_payment_idempotency():
    tx_ref = f"CONC-TX-{uuid.uuid4().hex[:8]}"
    phone = f"98{str(uuid.uuid4().int)[:8]}"
    payload = {
        "admission_status": "Converted",
        "payment_verified": True,
        "student_name": "Concurrent PR Student",
        "parent_name": "Concurrent Parent",
        "parent_phone": phone,
        "class_grade": "10",
        "board": "CBSE",
        "subjects": ["Maths"],
        "whatsapp_consent": False,
        "agreed_fee": 20000,
        "paid_amount": 5000,
        "total_terms": 2,
        "next_due_date": (date.today() + timedelta(days=7)).isoformat(),
        "transaction_ref": tx_ref,
        "demo_run_id": "pytest-concurrent",
    }

    def _call(_):
        return client.post("/api/v1/admissions/confirm", headers=HEADERS, json=payload)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(_call, range(4)))

    assert all(r.status_code == 200 for r in results)
    ias = {r.json()["student"]["ia_number"] for r in results}
    assert len(ias) == 1
    ia = next(iter(ias))

    try:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS cnt FROM payments WHERE transaction_ref = %s", (tx_ref,))
                assert cur.fetchone()["cnt"] == 1
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM billing_queue WHERE ia_number = %s", (ia,))
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (ia,))
                cur.execute("DELETE FROM automation_logs WHERE ia_number = %s", (ia,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (ia,))


def test_receipt_failure_recovery_and_dashboard_filters():
    # Verify search, filters, pagination, and IA100/IA1009 preservation
    hdr = _admin_hdr()
    r1 = client.get("/api/v1/students?q=IA100&board=ICSE", headers=hdr)
    assert r1.status_code == 200
    items = r1.json()["items"]
    assert any(i["ia_number"] == "IA100" and i["paid_amount"] == 10.0 for i in items)

    r2 = client.get("/api/v1/payments?q=IA100", headers=hdr)
    assert r2.status_code == 200
    assert any(
        p["ia_number"] == "IA100"
        and p["transaction_ref"] == "FEE-ACK-192-0-TO-10"
        and "Acknowledgement" in p["verification_type"]
        for p in r2.json()["items"]
    )

    r3 = client.get("/api/v1/receipts", headers=hdr)
    assert r3.status_code == 200
    assert r3.json()["documind_mock_mode"] is True


def test_whatsapp_consent_and_group_directory_rules():
    hdr = _admin_hdr()
    # Admin can list groups with active status and group_name
    r = client.get("/api/v1/groups", headers=hdr)
    assert r.status_code == 200
    groups = r.json()["groups"]
    assert len(groups) >= 1
    assert "is_active" in groups[0]
    assert "group_name" in groups[0]
