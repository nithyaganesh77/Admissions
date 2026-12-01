import concurrent.futures
import hashlib
import hmac
import json
import os
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from api.config import get_settings
from api.main import app
from api.security import mask_phone, normalize_indian_phone

client = TestClient(app)
API_KEY = get_settings().backend_api_key
HEADERS = {"X-API-Key": API_KEY}


def test_phone_normalization_and_masking():
    assert normalize_indian_phone("9876543210") == "+919876543210"
    assert normalize_indian_phone("098765 43210") == "+919876543210"
    assert normalize_indian_phone("+91-98765-43210") == "+919876543210"
    assert mask_phone("+919876543210") == "+91******3210"
    with pytest.raises(ValueError):
        normalize_indian_phone("12345")


def test_unauthorized_requests():
    r = client.post("/api/v1/enquiries", json={})
    assert r.status_code == 401

    r2 = client.get("/api/v1/dashboard/overview")
    assert r2.status_code == 401


def test_sibling_safe_enquiry_deduplication():
    shared_parent_phone = f"98{str(uuid.uuid4().int)[:8]}"
    # Sibling 1
    r1 = client.post(
        "/api/v1/enquiries",
        headers=HEADERS,
        json={
            "student_name": "Aarav Sharma",
            "parent_name": "Rajesh Sharma",
            "parent_phone": shared_parent_phone,
            "class_grade": "10",
            "board": "CBSE",
            "subjects": ["Maths", "Science"],
            "enquiry_source": "walk_in",
            "whatsapp_consent": True,
        },
    )
    assert r1.status_code == 200
    assert r1.json()["action"] == "created"

    # Sibling 2 sharing same parent_phone -> must NOT merge!
    r2 = client.post(
        "/api/v1/enquiries",
        headers=HEADERS,
        json={
            "student_name": "Diya Sharma",
            "parent_name": "Rajesh Sharma",
            "parent_phone": shared_parent_phone,
            "class_grade": "9",
            "board": "CBSE",
            "subjects": ["Maths"],
            "enquiry_source": "phone_call",
            "whatsapp_consent": True,
        },
    )
    assert r2.status_code == 200
    assert r2.json()["action"] == "created"
    assert r2.json()["enquiry"]["id"] != r1.json()["enquiry"]["id"]

    # Repeat enquiry for Sibling 1 -> must update interaction history
    r3 = client.post(
        "/api/v1/enquiries",
        headers=HEADERS,
        json={
            "student_name": "Aarav Sharma",
            "parent_name": "Rajesh Sharma",
            "parent_phone": shared_parent_phone,
            "class_grade": "10",
            "board": "CBSE",
            "enquiry_source": "whatsapp",
            "notes": "Follow-up via WhatsApp",
        },
    )
    assert r3.status_code == 200
    assert r3.json()["action"] == "updated"
    assert r3.json()["duplicate"] is True


def test_full_admission_invoice_sheets_whatsapp_and_installments():
    tx_ref = f"TXN-{uuid.uuid4().hex[:10]}"
    due_in_3_days = (date.today() + timedelta(days=3)).isoformat()

    # 1. Confirm Admission (Test Student, Class 10 CBSE, 30000 agreed, 10000 first payment)
    adm = client.post(
        "/api/v1/admissions/confirm",
        headers=HEADERS,
        json={
            "admission_status": "Converted",
            "payment_verified": True,
            "student_name": "Test Student",
            "parent_name": "Test Parent",
            "parent_phone": "9876543210",
            "student_phone": "9876543211",
            "class_grade": "10",
            "board": "CBSE",
            "subjects": ["Maths", "Science"],
            "whatsapp_consent": True,
            "agreed_fee": 30000,
            "paid_amount": 10000,
            "total_terms": 3,
            "next_due_date": due_in_3_days,
            "transaction_ref": tx_ref,
        },
    )
    assert adm.status_code == 200
    data = adm.json()
    assert data["idempotent_replay"] is False
    ia_number = data["student"]["ia_number"]
    assert ia_number.startswith("IA-2026-")
    assert data["student"]["balance_fee"] == 20000.0
    assert data["student"]["group_invite_link"] is not None
    assert data["activation_url"] is not None

    # 2. Duplicate webhook idempotency
    dup = client.post(
        "/api/v1/admissions/confirm",
        headers=HEADERS,
        json={
            "admission_status": "Converted",
            "payment_verified": True,
            "student_name": "Test Student",
            "parent_name": "Test Parent",
            "parent_phone": "9876543210",
            "class_grade": "10",
            "board": "CBSE",
            "agreed_fee": 30000,
            "paid_amount": 10000,
            "total_terms": 3,
            "transaction_ref": tx_ref,
        },
    )
    assert dup.status_code == 200
    assert dup.json()["idempotent_replay"] is True
    assert dup.json()["student"]["ia_number"] == ia_number

    # 3. DocuMind AI receipt in test mode + Mock PDF download
    inv = client.post(
        "/api/v1/receipts/generate",
        headers=HEADERS,
        json={
            "ia_number": ia_number,
            "student_id": data["student"]["id"],
            "payment_id": data["payment_id"],
            "customer_name": "Test Parent",
            "customer_phone": "+919876543210",
            "amount_paid": 10000,
            "agreed_fee": 30000,
            "balance_fee": 20000,
            "total_terms": 3,
            "transaction_ref": tx_ref,
        },
    )
    assert inv.status_code == 200
    assert inv.json()["mode"] in ("mock", "remote_test")
    assert inv.json()["provider"] == "documind_ai"
    assert inv.json()["receipt_number"] is not None
    assert inv.json()["document_id"] is not None

    pdf_resp = client.get(inv.json()["receipt_pdf_url"])
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF-")

    # 4. Google Sheets simulated sync
    sh = client.post(
        "/api/v1/sheets/sync",
        headers=HEADERS,
        json={"tab_name": "Master_Admissions", "values": [ia_number, "Test Student", 30000, 10000, 20000]},
    )
    assert sh.status_code == 200
    assert sh.json()["status"] in ("simulated_append", "upserted", "created", "updated")

    # 5. WhatsApp welcome message in mock mode
    wa = client.post(
        "/api/v1/whatsapp/send",
        headers=HEADERS,
        json={
            "ia_number": ia_number,
            "to_phone": "+919876543210",
            "template_name": "admission_welcome_kit",
            "consent_granted": True,
            "body_params": ["Test Parent", "Test Student", ia_number, "10", "CBSE"],
        },
    )
    assert wa.status_code == 200
    assert wa.json()["status"] == "sent"

    # 6. Fee reminders query includes our student (due in 3 days)
    rem = client.get("/api/v1/reminders/due", headers=HEADERS)
    assert rem.status_code == 200
    ia_list = [s["ia_number"] for s in rem.json()["students"]]
    assert ia_number in ia_list

    # 7. Overpayment rejected
    bad_pay = client.post(
        "/api/v1/payments/installment",
        headers=HEADERS,
        json={"ia_number": ia_number, "payment_verified": True, "amount": 50000, "transaction_ref": f"BAD-{uuid.uuid4().hex[:6]}"},
    )
    assert bad_pay.status_code == 422

    # 8. Remaining full payment -> balance becomes 0, status Paid
    full_pay = client.post(
        "/api/v1/payments/installment",
        headers=HEADERS,
        json={"ia_number": ia_number, "payment_verified": True, "amount": 20000, "transaction_ref": f"FULL-{uuid.uuid4().hex[:8]}"},
    )
    assert full_pay.status_code == 200
    assert full_pay.json()["student"]["balance_fee"] == 0.0
    assert full_pay.json()["student"]["payment_status"] == "Paid"


def test_concurrent_admissions_unique_ia_numbers():
    def _submit(idx: int):
        return client.post(
            "/api/v1/admissions/confirm",
            headers=HEADERS,
            json={
                "admission_status": "Converted",
                "payment_verified": True,
                "student_name": f"Concurrent Student {idx}",
                "parent_name": f"Concurrent Parent {idx}",
                "parent_phone": f"98765000{idx:02d}",
                "class_grade": "10",
                "board": "CBSE",
                "agreed_fee": 25000,
                "paid_amount": 5000,
                "total_terms": 2,
                "transaction_ref": f"CONC-{uuid.uuid4().hex[:10]}",
            },
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(_submit, range(5)))

    assert all(r.status_code == 200 for r in results)
    ia_numbers = [r.json()["student"]["ia_number"] for r in results]
    assert len(set(ia_numbers)) == 5


def test_invalid_hmac_and_missing_group_and_invalid_phone():
    # Invalid phone
    r_phone = client.post(
        "/api/v1/enquiries",
        headers=HEADERS,
        json={
            "student_name": "Bad Phone",
            "parent_name": "Parent",
            "parent_phone": "123",
            "class_grade": "10",
            "board": "CBSE",
        },
    )
    assert r_phone.status_code == 422

    # Invalid HMAC signature
    r_hmac = client.post(
        "/api/v1/admissions/confirm",
        headers={**HEADERS, "X-Webhook-Signature": "sha256=deadbeef"},
        json={"admission_status": "Converted", "payment_verified": True},
    )
    assert r_hmac.status_code == 401

    # Missing batch group handled gracefully
    r_nogrp = client.post(
        "/api/v1/admissions/confirm",
        headers=HEADERS,
        json={
            "admission_status": "Converted",
            "payment_verified": True,
            "student_name": "IB Student",
            "parent_name": "IB Parent",
            "parent_phone": "9811112222",
            "class_grade": "8",
            "board": "IB",
            "agreed_fee": 20000,
            "paid_amount": 20000,
            "total_terms": 1,
            "transaction_ref": f"NOGRP-{uuid.uuid4().hex[:8]}",
        },
    )
    assert r_nogrp.status_code == 200
    assert r_nogrp.json()["student"]["group_invite_link"] is None


def test_enquiry_status_lifecycle_and_dashboard_rbac_and_activation():
    # 1. Create enquiry & update status to Converted -> must NOT create admission
    ph = f"98{str(uuid.uuid4().int)[:8]}"
    enq = client.post(
        "/api/v1/enquiries",
        headers=HEADERS,
        json={
            "student_name": "Lifecycle Student",
            "parent_name": "Lifecycle Parent",
            "parent_phone": ph,
            "class_grade": "12",
            "board": "ISC",
            "enquiry_source": "walk_in",
        },
    ).json()
    enq_id = enq["enquiry"]["id"]

    for st_val in ["Follow-up", "Interested", "Pending payment", "Converted"]:
        r_st = client.patch(
            f"/api/v1/enquiries/{enq_id}/status",
            headers=HEADERS,
            json={"followup_status": st_val},
        )
        assert r_st.status_code == 200
        assert r_st.json()["enquiry"]["followup_status"] == st_val
        assert r_st.json()["admission_created"] is False

    # 2. Dashboard login & RBAC (counselor vs admin)
    admin_tok = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"}).json()["access_token"]
    staff_tok = client.post("/api/v1/auth/login", json={"username": "counselor", "password": "Staff@12345"}).json()["access_token"]

    ov = client.get("/api/v1/dashboard/overview", headers={"Authorization": f"Bearer {admin_tok}"})
    assert ov.status_code == 200
    assert ov.json()["integration_modes"]["test_mode"] is True

    demo = client.get("/api/v1/demo/state", headers={"Authorization": f"Bearer {staff_tok}"})
    assert demo.status_code == 200

    # Counselor cannot retry failed logs (403)
    log_id = client.post(
        "/api/v1/logs",
        headers=HEADERS,
        json={"workflow_name": "02_admission_payment_onboarding", "status": "error", "error_message": "Simulated test error"},
    ).json()["log_id"]
    r_staff_retry = client.post(f"/api/v1/logs/{log_id}/retry", headers={"Authorization": f"Bearer {staff_tok}"})
    assert r_staff_retry.status_code == 403

    r_admin_retry = client.post(f"/api/v1/logs/{log_id}/retry", headers={"Authorization": f"Bearer {admin_tok}"})
    assert r_admin_retry.status_code == 200
    assert r_admin_retry.json()["status"] == "retrying"

    # 3. Activation link verification
    adm = client.post(
        "/api/v1/admissions/confirm",
        headers=HEADERS,
        json={
            "enquiry_id": enq_id,
            "admission_status": "Converted",
            "payment_verified": True,
            "student_name": "Lifecycle Student",
            "parent_name": "Lifecycle Parent",
            "parent_phone": ph,
            "class_grade": "12",
            "board": "ISC",
            "agreed_fee": 40000,
            "paid_amount": 20000,
            "total_terms": 2,
            "transaction_ref": f"ACT-{uuid.uuid4().hex[:8]}",
        },
    ).json()
    ia_num = adm["student"]["ia_number"]
    token = adm["activation_url"].split("token=")[-1]
    act = client.get(f"/api/v1/activate?ia={ia_num}&token={token}")
    assert act.status_code == 200
    assert act.json()["status"] == "activated"

    # 4. Simulated failure mode returns 502 in TEST_MODE
    sim = client.post(
        "/api/v1/invoices/generate",
        headers=HEADERS,
        json={
            "ia_number": ia_num,
            "customer_name": "Lifecycle Parent",
            "customer_phone": f"+91{ph}",
            "amount_paid": 20000,
            "agreed_fee": 40000,
            "balance_fee": 20000,
            "transaction_ref": f"SIM-{uuid.uuid4().hex[:6]}",
            "simulate_failure": True,
        },
    )
    assert sim.status_code == 502


def test_accountant_rbac_tracker_student_profile_and_integrations():
    acc_tok = client.post("/api/v1/auth/login", json={"username": "accountant", "password": "Accountant@12345"}).json()["access_token"]
    admin_tok = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"}).json()["access_token"]

    # Accountant can access invoices and overview, but NOT integration settings (403)
    assert client.get("/api/v1/invoices", headers={"Authorization": f"Bearer {acc_tok}"}).status_code == 200
    assert client.get("/api/v1/integrations/status", headers={"Authorization": f"Bearer {acc_tok}"}).status_code == 403

    # Admin can access integrations status and never sees secret keys
    intg = client.get("/api/v1/integrations/status", headers={"Authorization": f"Bearer {admin_tok}"})
    assert intg.status_code == 200
    assert "api_key" not in intg.text.lower()

    # Create a student and verify 12-step tracker + student profile
    ph = f"98{str(uuid.uuid4().int)[:8]}"
    adm = client.post(
        "/api/v1/admissions/confirm",
        headers=HEADERS,
        json={
            "admission_status": "Converted",
            "payment_verified": True,
            "student_name": "Tracker Student",
            "parent_name": "Tracker Parent",
            "parent_phone": ph,
            "class_grade": "10",
            "board": "CBSE",
            "agreed_fee": 30000,
            "paid_amount": 10000,
            "total_terms": 3,
            "next_due_date": "2026-12-15",
            "transaction_ref": f"TRK-{uuid.uuid4().hex[:8]}",
        },
    ).json()
    ia = adm["student"]["ia_number"]

    trk = client.get(f"/api/v1/admissions/{ia}/tracker", headers={"Authorization": f"Bearer {acc_tok}"})
    assert trk.status_code == 200
    assert len(trk.json()["steps"]) == 12

    prof = client.get(f"/api/v1/students/{ia}", headers={"Authorization": f"Bearer {acc_tok}"})
    assert prof.status_code == 200
    assert prof.json()["student"]["ia_number"] == ia
