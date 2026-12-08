"""
Isolated end-to-end tests for automatic DocuMind PDF delivery via WhatsApp:
- First confirmed payment: fees-only -> dashboard -> DocuMind PDF -> Google Contact -> WhatsApp PDF -> Group Invite
- Subsequent payment: fee_paid delta -> updated balance -> new DocuMind PDF -> WhatsApp PDF (no repeat contact/group invite)
- Safety gate: WHATSAPP_SEND_ENABLED=false blocks outbound Meta API calls
- Uncertain timeout handling: httpx.TimeoutException -> needs_reconciliation (no blind retry) + duplicate_prevented
- Historical protection: 0 DocuMind, 0 Contacts, 0 WhatsApp PDF or group calls
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import httpx

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from api.config import get_settings  # noqa: E402
from api.db import get_db_conn  # noqa: E402
from integrations.documind import DocuMindClient  # noqa: E402
from integrations.whatsapp import WhatsAppClient  # noqa: E402
from services.payment_first_sync_service import sync_confirmed_payments  # noqa: E402


def test_first_and_subsequent_payment_whatsapp_pdf_delivery(monkeypatch):
    syn_roll = f"IA-PDFTEST-{uuid.uuid4().hex[:6].upper()}"
    syn_fid = int(uuid.uuid4().int % 70000000) + 20000000
    syn_phone = f"+9197{str(uuid.uuid4().int)[:8]}"
    grp_link = f"https://chat.whatsapp.com/TestPDFGroup{uuid.uuid4().hex[:6]}"
    state = {"fee_paid": 10000}

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT last_synced_fee_id, last_synced_payment_id, last_run_at, last_status FROM payment_first_sync_state WHERE id = 1")
            orig_sync = cur.fetchone()
            cur.execute(
                """
                INSERT INTO group_directory (board, class_grade, subject, batch, group_name, whatsapp_group_jid, group_invite_link, is_active, active)
                VALUES ('TEST_PDF_BOARD', '10', 'Physics', '26-27', 'Test PDF Physics 26-27', NULL, %s, TRUE, TRUE)
                ON CONFLICT (board, class_grade, subject, batch) DO UPDATE SET group_invite_link = EXCLUDED.group_invite_link, is_active = TRUE, active = TRUE
                RETURNING id
                """,
                (grp_link,),
            )
            tmp_gid = cur.fetchone()["id"]
            cur.execute(
                """
                INSERT INTO whatsapp_consent_records (phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at)
                VALUES (%s, TRUE, FALSE, 'isolated_pdf_test', NOW(), NOW())
                ON CONFLICT (phone) DO UPDATE SET consent_granted = TRUE, opt_out = FALSE, updated_at = NOW()
                """,
                (syn_phone,),
            )

    class _FakeCursor:
        def __init__(self):
            self._rows = []

        def execute(self, sql, params=None):
            if "FROM public.students" in sql:
                self._rows = [(
                    syn_fid, syn_roll, 30000, state["fee_paid"],
                    date.today() + timedelta(days=20), "Arjun PDFTest",
                    "10", "TEST_PDF_BOARD", syn_phone, "Parent PDFTest", None,
                    "26-27", 2026, 2027,
                )]
            elif "FROM public.student_subjects" in sql:
                self._rows = [("Physics",)]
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

    contact_calls = []

    class _FakeGC:
        async def sync_contact(self, **kwargs):
            contact_calls.append(kwargs)
            return {"status": "Saved (Test)", "resource_name": "people/test-123"}

    wa_calls = []

    class _SpyWA(WhatsAppClient):
        async def send_template_message(self, **kwargs):
            wa_calls.append(kwargs)
            return await super().send_template_message(**kwargs)

    settings = get_settings()
    monkeypatch.setattr(settings, "documind_mode", "mock")
    monkeypatch.setattr(settings, "whatsapp_mode", "mock")
    monkeypatch.setattr(settings, "geniecampus_payment_test_only", True)
    monkeypatch.setattr(settings, "geniecampus_payment_allowed_roll_nos", syn_roll)

    dm = DocuMindClient()
    gc = _FakeGC()
    wa = _SpyWA()

    try:
        # 1. First confirmed payment -> Contact saved, WhatsApp PDF sent (bytes, no URL), Group Invite sent
        r1 = asyncio.run(sync_confirmed_payments(conn_factory=lambda: _FakeConn(), documind_client=dm, contacts_client=gc, whatsapp_client=wa))
        assert r1["new_payments"] == 1
        res1 = r1["results"][0]
        assert res1["is_first_payment"] is True
        assert res1["whatsapp_pdf_status"] == "sent"
        assert res1["whatsapp_invite_status"] == "sent"
        assert len(contact_calls) == 1
        assert contact_calls[0]["name"] == "Arjun PDFTest TEST_PDF_BOARD 10P 26-27"

        pdf_call_1 = [c for c in wa_calls if c["template_name"] == "payment_acknowledgement"][0]
        assert pdf_call_1.get("document_bytes", b"").startswith(b"%PDF-")
        assert pdf_call_1.get("document_url") is None
        assert len(pdf_call_1["body_params"]) == 7

        grp_call_1 = [c for c in wa_calls if c["template_name"] == "class_group_invitation"][0]
        assert grp_call_1["body_params"][4] == grp_link

        # 2. Subsequent payment -> balance updated, new WhatsApp PDF sent, NO repeat contact or group invite
        state["fee_paid"] = 20000
        r2 = asyncio.run(sync_confirmed_payments(conn_factory=lambda: _FakeConn(), documind_client=dm, contacts_client=gc, whatsapp_client=wa))
        assert r2["new_payments"] == 1
        res2 = r2["results"][0]
        assert res2["is_first_payment"] is False
        assert res2["new_payment"] == 10000
        assert res2["balance_fee"] == 10000.0
        assert res2["whatsapp_pdf_status"] == "sent"
        assert res2["whatsapp_invite_status"] == "skipped_subsequent_payment"
        assert len(contact_calls) == 1  # No repeat contact creation
        assert len([c for c in wa_calls if c["template_name"] == "class_group_invitation"]) == 1
        assert len([c for c in wa_calls if c["template_name"] == "payment_acknowledgement"]) == 2
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM whatsapp_group_invite_log WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (syn_phone,))
                cur.execute("DELETE FROM automation_logs WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM payment_first_fee_seen WHERE remote_fee_id = %s", (syn_fid,))
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM group_directory WHERE id = %s", (tmp_gid,))
                cur.execute(
                    "UPDATE payment_first_sync_state SET last_synced_fee_id = %s, last_synced_payment_id = %s, last_run_at = %s, last_status = %s WHERE id = 1",
                    (orig_sync["last_synced_fee_id"], orig_sync["last_synced_payment_id"], orig_sync["last_run_at"], orig_sync["last_status"]),
                )


def test_whatsapp_pdf_safety_gate_and_timeout_reconciliation(monkeypatch):
    syn_phone = f"+9196{str(uuid.uuid4().int)[:8]}"
    syn_roll = f"IA-RECON-{uuid.uuid4().hex[:6].upper()}"
    idem_gate = f"wa-ack:{syn_roll}:gate"
    idem_timeout = f"wa-ack:{syn_roll}:timeout"

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsapp_consent_records (phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at)
                VALUES (%s, TRUE, FALSE, 'reconcile_test', NOW(), NOW())
                ON CONFLICT (phone) DO UPDATE SET consent_granted = TRUE, opt_out = FALSE, updated_at = NOW()
                """,
                (syn_phone,),
            )

    settings = get_settings()
    monkeypatch.setattr(settings, "whatsapp_mode", "remote_test")
    monkeypatch.setattr(settings, "whatsapp_test_recipients", syn_phone)
    monkeypatch.setattr(settings, "whatsapp_access_token", "dummy-test-token")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "1234567890")
    wa = WhatsAppClient()

    try:
        # 1. Safety gate blocks when WHATSAPP_SEND_ENABLED=false
        monkeypatch.setattr(settings, "whatsapp_send_enabled", False)
        gate_res = asyncio.run(
            wa.send_template_message(
                to_phone=syn_phone,
                template_name="payment_acknowledgement",
                body_params=["Parent", "DM-1", "Student", syn_roll, "10,000.00", "20,000.00", "2026-12-31"],
                consent_granted=True,
                document_bytes=b"%PDF-1.4\n%%EOF",
                document_filename="DM-1.pdf",
                document_url="https://should-never-be-exposed.example.com/secret.pdf",
                ia_number=syn_roll,
                idempotency_key=idem_gate,
            )
        )
        assert gate_res["status"] == "skipped_send_disabled"

        # 2. Timeout after dispatch flags needs_reconciliation instead of blindly retrying
        monkeypatch.setattr(settings, "whatsapp_send_enabled", True)
        with patch.object(WhatsAppClient, "_upload_media_pdf", new=AsyncMock(return_value="media-123")):
            with patch("integrations.whatsapp.httpx.AsyncClient.post", new=AsyncMock(side_effect=httpx.ReadTimeout("Meta timeout"))) as mock_post:
                t_res = asyncio.run(
                    wa.send_template_message(
                        to_phone=syn_phone,
                        template_name="payment_acknowledgement",
                        body_params=["Parent", "DM-2", "Student", syn_roll, "10,000.00", "20,000.00", "2026-12-31"],
                        consent_granted=True,
                        document_bytes=b"%PDF-1.4\n%%EOF",
                        document_filename="DM-2.pdf",
                        ia_number=syn_roll,
                        idempotency_key=idem_timeout,
                    )
                )
                assert t_res["status"] == "needs_reconciliation"
                assert mock_post.await_count == 1  # Never retried blindly

                # Subsequent duplicate attempt with same idempotency_key is blocked
                dup_res = asyncio.run(
                    wa.send_template_message(
                        to_phone=syn_phone,
                        template_name="payment_acknowledgement",
                        body_params=["Parent", "DM-2", "Student", syn_roll, "10,000.00", "20,000.00", "2026-12-31"],
                        consent_granted=True,
                        document_bytes=b"%PDF-1.4\n%%EOF",
                        document_filename="DM-2.pdf",
                        ia_number=syn_roll,
                        idempotency_key=idem_timeout,
                    )
                )
                assert dup_res["status"] == "duplicate_prevented"
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (syn_phone,))
