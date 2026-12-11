import hashlib
import hmac
import json
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from api.config import get_settings
from api.db import get_db_conn
from api.main import app
from api.security import create_access_token, mask_phone, normalize_indian_phone

client = TestClient(app)
SETTINGS = get_settings()
HEADERS = {"X-API-Key": SETTINGS.backend_api_key}


def _admin_headers() -> dict:
    tok = create_access_token("admin", "admin")
    return {"Authorization": f"Bearer {tok}"}


def _accountant_headers() -> dict:
    tok = create_access_token("accountant", "accountant")
    return {"Authorization": f"Bearer {tok}"}


def test_phone_normalization_and_masking():
    assert normalize_indian_phone("9876543210") == "+919876543210"
    assert normalize_indian_phone("098765 43210") == "+919876543210"
    assert normalize_indian_phone("+91-98765-43210") == "+919876543210"
    assert mask_phone("+919876543210") == "+91******3210"
    with pytest.raises(ValueError):
        normalize_indian_phone("12345")


def test_unauthorized_requests():
    r = client.post("/api/v1/receipts/generate", json={})
    assert r.status_code == 401

    r2 = client.get("/api/v1/dashboard/overview")
    assert r2.status_code == 401


def test_disabled_prepayment_and_demo_endpoints_return_410():
    admin_hdr = _admin_headers()
    for method, path in [
        ("POST", "/api/v1/enquiries"),
        ("GET", "/api/v1/enquiries"),
        ("GET", "/api/v1/enquiries/followups"),
        ("GET", "/api/v1/enquiries/railway-sync-status"),
        ("GET", "/api/v1/reminders/due"),
        ("GET", "/api/v1/demo/state"),
        ("POST", "/api/v1/demo/complete-run"),
    ]:
        hdr = HEADERS if (method == "POST" and path == "/api/v1/enquiries") or path == "/api/v1/reminders/due" else admin_hdr
        resp = client.request(method, path, headers=hdr, json={} if method == "POST" else None)
        assert resp.status_code == 410, f"Expected 410 for {method} {path}, got {resp.status_code}"


def test_dashboard_overview_excludes_synthetic_and_legacy_test_records():
    # Create one genuinely new post-cutover student so we verify it IS displayed
    # while historical (IA100/IA1009), demo, and synthetic records are ALL excluded.
    new_roll = f"IA-POSTCUT-{uuid.uuid4().hex[:6].upper()}"
    new_phone = f"+9198{str(uuid.uuid4().int)[:8]}"
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students (
                    ia_number, student_name, parent_name, class_grade, board,
                    parent_phone, gross_fee, discount_amount, agreed_fee, paid_amount,
                    total_terms, admission_status, payment_status, onboarding_status,
                    is_historical
                )
                VALUES (%s, 'PostCutover Student', 'PostCutover Parent', '10', 'CBSE',
                        %s, 30000, 0, 30000, 12000, 3, 'Converted', 'Partial', 'Completed', FALSE)
                """,
                (new_roll, new_phone),
            )
    try:
        resp = client.get("/api/v1/dashboard/overview", headers=_admin_headers())
        assert resp.status_code == 200
        data = resp.json()
        m = data["metrics"]
        assert m["total_students"] >= 1
        assert m["total_agreed_fees"] >= 30000.0
        assert m["total_collected"] >= 12000.0
        assert m["total_outstanding"] >= 18000.0
        assert m["test_records_excluded"] >= 1
        shown_rolls = {s["ia_number"] for s in data["students"]}
        assert new_roll in shown_rolls
        assert "IA100" not in shown_rolls
        assert "IA1009" not in shown_rolls
        assert not any(
            s["ia_number"].startswith(("IA-TEST", "IA-DUMMY", "IA-DMVERIFY", "IA-SIM", "IA-PR-", "PYTEST", "IA-HIST", "IA64278", "IA74278"))
            for s in data["students"]
        )

        # Also verify /api/v1/students and /api/v1/invoices exclude historical & synthetic records
        r_stu = client.get("/api/v1/students", headers=_admin_headers())
        assert r_stu.status_code == 200
        ui_rolls = {s["ia_number"] for s in r_stu.json()["items"]}
        assert new_roll in ui_rolls
        assert "IA100" not in ui_rolls
        assert "IA1009" not in ui_rolls

        r_inv = client.get("/api/v1/invoices", headers=_admin_headers())
        assert r_inv.status_code == 200
        inv_rolls = {i["ia_number"] for i in r_inv.json()["invoices"]}
        assert new_roll in inv_rolls
        assert "IA100" not in inv_rolls
        assert "IA1009" not in inv_rolls
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM students WHERE ia_number = %s", (new_roll,))


def test_receipt_deduplication_idempotency():
    run_tag = f"pytest-{uuid.uuid4().hex[:8]}"
    tx_ref = f"PYTEST-TX-{uuid.uuid4().hex[:8]}"
    due_date = (date.today() + timedelta(days=5)).isoformat()
    phone = f"98{str(uuid.uuid4().int)[:8]}"

    adm_raw = json.dumps(
        {
            "admission_status": "Converted",
            "payment_verified": True,
            "student_name": "Pytest Dedup Student",
            "parent_name": "Pytest Parent",
            "parent_phone": phone,
            "class_grade": "10",
            "board": "CBSE",
            "subjects": ["Maths"],
            "whatsapp_consent": False,
            "agreed_fee": 20000,
            "paid_amount": 5000,
            "total_terms": 2,
            "next_due_date": due_date,
            "transaction_ref": tx_ref,
            "demo_run_id": run_tag,
        }
    ).encode("utf-8")
    adm_sig = "sha256=" + hmac.new(
        SETTINGS.webhook_secret.encode("utf-8"),
        adm_raw,
        hashlib.sha256,
    ).hexdigest()
    adm = client.post(
        "/api/v1/admissions/confirm",
        content=adm_raw,
        headers={
            **HEADERS,
            "Content-Type": "application/json",
            "X-Webhook-Signature": adm_sig,
        },
    )
    assert adm.status_code == 200
    ia = adm.json()["student"]["ia_number"]

    try:
        payload = {
            "ia_number": ia,
            "customer_name": "Pytest Parent",
            "customer_phone": f"+91{phone}",
            "amount_paid": 5000,
            "agreed_fee": 20000,
            "balance_fee": 15000,
            "total_terms": 2,
            "transaction_ref": tx_ref,
        }
        r1 = client.post("/api/v1/receipts/generate", headers=HEADERS, json=payload)
        assert r1.status_code == 200
        rec1 = r1.json().get("receipt_number")

        # Second call (e.g. if n8n and backend both fire) MUST be idempotent
        r2 = client.post("/api/v1/receipts/generate", headers=HEADERS, json=payload)
        assert r2.status_code == 200
        assert r2.json().get("idempotent_replay") is True
        assert r2.json().get("receipt_number") == rec1

        # Mock PDF endpoint must clearly mark NOT OFFICIAL (authenticated)
        pdf_resp = client.get(f"/api/v1/receipts/{ia}/mock-pdf", headers=_admin_headers())
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers.get("X-Mock-Receipt") == "true"
        assert "MOCK_NOT_OFFICIAL.pdf" in pdf_resp.headers.get("Content-Disposition", "")
        assert b"%PDF-" in pdf_resp.content
        assert b"NOT AN OFFICIAL RECEIPT" in pdf_resp.content
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM billing_queue WHERE ia_number = %s", (ia,))
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (ia,))
                cur.execute("DELETE FROM automation_logs WHERE ia_number = %s", (ia,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (ia,))


def test_mock_pdf_unverified_student_rejected():
    # A student with no generated receipt yet -> must return 409, not fabricate a PDF
    roll = f"IA-TEST-NR-{uuid.uuid4().hex[:6]}"
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students (ia_number, student_name, parent_name, parent_phone, class_grade, board, gross_fee, agreed_fee, paid_amount, demo_run_id)
                VALUES (%s, 'No Receipt Student', 'Parent', '+919876543210', '10', 'CBSE', 10000, 10000, 100, 'pytest-noreceipt')
                """,
                (roll,),
            )
    try:
        resp = client.get(f"/api/v1/receipts/{roll}/mock-pdf", headers=_admin_headers())
        assert resp.status_code == 409
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM students WHERE ia_number = %s", (roll,))


def test_rbac_and_five_dashboard_apis():
    admin_hdr = _admin_headers()
    acc_hdr = _accountant_headers()

    for path in (
        "/api/v1/dashboard/overview",
        "/api/v1/students",
        "/api/v1/students/IA100",
        "/api/v1/students/IA1009",
        "/api/v1/payments",
        "/api/v1/receipts",
    ):
        assert client.get(path, headers=acc_hdr).status_code == 200

    # Settings endpoints require admin
    assert client.get("/api/v1/integrations/status", headers=acc_hdr).status_code == 403
    assert client.get("/api/v1/integrations/status", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/groups", headers=admin_hdr).status_code == 200


def test_invalid_geniecampus_hmac_rejected():
    ts = str(int(1700000000))
    raw = json.dumps({"event_id": "bad-sig"}).encode()
    sig = hmac.new(b"wrong-secret", f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
    resp = client.post(
        "/api/v1/webhooks/geniecampus",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Intellekt-Event-Id": "bad-sig",
            "X-Intellekt-Timestamp": ts,
            "X-Intellekt-Signature": f"sha256={sig}",
        },
    )
    assert resp.status_code == 401
