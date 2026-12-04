import asyncio
import uuid
from datetime import date, timedelta

from fastapi.testclient import TestClient

from api.config import get_settings
from api.db import get_db_conn
from api.main import app
from services.payment_first_sync_service import (
    is_historical_student,
    resume_post_receipt_onboarding,
    retry_failed_google_contacts,
    sync_confirmed_payments,
)

client = TestClient(app)
SETTINGS = get_settings()
HEADERS = {"X-API-Key": SETTINGS.backend_api_key}


def test_historical_baseline_captured_and_ia100_ia1009_protected():
    assert is_historical_student("IA100") is True
    assert is_historical_student("IA1009") is True
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT historical_baseline_captured, historical_baseline_count FROM payment_first_sync_state WHERE id = 1")
            st = cur.fetchone()
            assert st["historical_baseline_captured"] is True
            assert int(st["historical_baseline_count"]) >= 2


def test_historical_protection_cannot_be_bypassed_by_api_or_resume():
    # Attempting to call /contacts/sync, /whatsapp/send, or /admissions/confirm for IA100 must return 403
    r1 = client.post(
        "/api/v1/contacts/sync",
        headers=HEADERS,
        json={"name": "anjana ICSE 11B 27-28", "phone": "+917584212364", "ia_number": "IA100"},
    )
    assert r1.status_code == 403

    r2 = client.post(
        "/api/v1/whatsapp/send",
        headers=HEADERS,
        json={
            "ia_number": "IA100",
            "to_phone": "+917584212364",
            "template_name": "class_group_invitation",
            "body_params": ["anjana", "Class 11", "https://chat.whatsapp.com/test"],
            "consent_granted": True,
        },
    )
    assert r2.status_code == 403

    r3 = client.post(
        "/api/v1/admissions/confirm",
        headers=HEADERS,
        json={
            "ia_number": "IA100",
            "admission_status": "Converted",
            "payment_verified": True,
            "student_name": "anjana",
            "parent_name": "Parent",
            "parent_phone": "7584212364",
            "class_grade": "11",
            "board": "ICSE",
            "agreed_fee": 10000,
            "paid_amount": 10,
            "transaction_ref": f"BYPASS-{uuid.uuid4().hex[:6]}",
        },
    )
    assert r3.status_code == 403


def test_historical_unpaid_and_subsequent_payment_never_create_contact_or_wa(monkeypatch):
    hist_roll = f"IA-HIST-{uuid.uuid4().hex[:6].upper()}"
    hist_fee_id = int(uuid.uuid4().int % 80000000) + 10000000
    hist_phone = f"98{str(uuid.uuid4().int)[:8]}"
    state = {"fee_paid": 0}
    contact_calls = []
    wa_calls = []

    class _FakeCursor:
        def __init__(self):
            self._rows = []

        def execute(self, sql, params=None):
            if "FROM public.students" in sql:
                self._rows = [(
                    hist_fee_id, hist_roll, 20000, state["fee_paid"],
                    date.today() + timedelta(days=15), "Historical Test",
                    "10", "CBSE", hist_phone, "Hist Parent", None, "26-27", 2026, 2027,
                )]
            elif "FROM public.student_subjects" in sql:
                self._rows = [("Physics",), ("Mathematics",)]
            else:
                self._rows = []

        def fetchall(self):
            return self._rows

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _FakeGC:
        async def sync_contact(self, **kwargs):
            contact_calls.append(kwargs)
            return {"status": "Saved"}

    class _FakeWA:
        async def send_template_message(self, **kwargs):
            wa_calls.append(kwargs)
            return {"status": "sent"}

    class _FakeDM:
        async def create_receipt(self, payload):
            return {"document_id": f"doc-{uuid.uuid4().hex[:8]}", "receipt_number": f"MOCK-ACK-{uuid.uuid4().hex[:6]}"}

    settings = get_settings()
    monkeypatch.setattr(settings, "geniecampus_payment_test_only", True)
    monkeypatch.setattr(settings, "geniecampus_payment_allowed_roll_nos", hist_roll)

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO historical_student_baseline (roll_no, remote_fee_id, baseline_fee_paid, baseline_total_fee) VALUES (%s, %s, 0, 20000)",
                (hist_roll, hist_fee_id),
            )

    try:
        # 1. Existing unpaid historical student -> 0 -> nothing
        r0 = asyncio.run(sync_confirmed_payments(conn_factory=lambda: _FakeConn(), documind_client=_FakeDM(), contacts_client=_FakeGC(), whatsapp_client=_FakeWA()))
        assert r0["new_payments"] == 0
        assert len(contact_calls) == 0 and len(wa_calls) == 0

        # 2. Historical student later pays 5000 -> fees updated + ack generated, NEVER contact or WA
        state["fee_paid"] = 5000
        r1 = asyncio.run(sync_confirmed_payments(conn_factory=lambda: _FakeConn(), documind_client=_FakeDM(), contacts_client=_FakeGC(), whatsapp_client=_FakeWA()))
        assert r1["new_payments"] == 1
        assert r1["results"][0]["contact_sync_status"] == "Not Applicable (Historical)"
        assert r1["results"][0]["whatsapp_invite_status"] == "skipped_historical_student"
        assert len(contact_calls) == 0 and len(wa_calls) == 0

        # 3. Historical failed contact retry remains blocked
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO google_contacts_sync (phone, contact_name, sync_status) VALUES (%s, 'Should Not Retry', 'Failed') ON CONFLICT (phone) DO UPDATE SET sync_status = 'Failed'",
                    (f"+91{hist_phone}",),
                )
        retried = asyncio.run(retry_failed_google_contacts(contacts_client=_FakeGC(), test_only=True, allowed_rolls={hist_roll}))
        assert len(retried) == 0
        assert len(contact_calls) == 0
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (f"+91{hist_phone}",))
                cur.execute("DELETE FROM payment_first_fee_seen WHERE remote_fee_id = %s", (hist_fee_id,))
                cur.execute("DELETE FROM billing_queue WHERE ia_number = %s", (hist_roll,))
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (hist_roll,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (hist_roll,))
                cur.execute("DELETE FROM historical_student_baseline WHERE roll_no = %s", (hist_roll,))
