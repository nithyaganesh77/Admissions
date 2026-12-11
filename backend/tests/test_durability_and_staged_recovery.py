"""
Regression tests for Check 7 & Check 9 fixes:
1. Production mock/test document prevention (real students never receive mock docs).
2. Full staged-activation handoff (Stage 1 -> Stage 2 -> Stage 3 -> Stage 4) with ZERO lost payments
   and ZERO duplicate docs, contacts, PDFs, or group invitations.
3. Billing queue payload uses PAYMENT_ACKNOWLEDGEMENT + observed IST timestamp (no payment_date/UPI)
   and resumes onboarding cleanly via payments/students (no legacy payment_first_sync_seen).
4. Uncertain WhatsApp timeout reconciliation (needs_reconciliation) never blindly retries and
   reconciles cleanly once Meta webhook arrives; bounded retries cap transient failures.
5. Missing group links never block recovered payment PDF delivery; worker execute_job matches
   resume_post_receipt_onboarding signature.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone

from api.config import get_settings
from api.db import get_db_conn
from integrations.documind import DocuMindClient
from integrations.google_contacts import GoogleContactsClient
from integrations.whatsapp import WhatsAppClient
from services.billing_queue_service import retry_due_billing_items
from services.payment_first_sync_service import (
    reconcile_and_retry_whatsapp_outbox,
    retry_failed_google_contacts,
    sync_confirmed_payments,
)
from worker.main import execute_job


def test_real_student_refuses_mock_documind_and_staged_activation_resumes_end_to_end(monkeypatch):
    # Use a realistic non-synthetic admission ID (not starting with IA-TEST etc.)
    real_roll = f"IA9{str(uuid.uuid4().int)[:5]}"
    fee_id = 35000 + int(uuid.uuid4().int % 10000)
    phone = f"+9195{str(uuid.uuid4().int)[:8]}"
    grp_link = f"https://chat.whatsapp.com/StageTest{uuid.uuid4().hex[:6]}"

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT last_synced_fee_id, last_synced_payment_id, last_run_at, last_status, synced_count FROM payment_first_sync_state WHERE id = 1")
            orig_sync = dict(cur.fetchone())
            cur.execute(
                """
                INSERT INTO group_directory (board, class_grade, subject, batch, group_name, group_invite_link, is_active, active)
                VALUES ('CBSE', '10', 'Physics', '26-27', 'Stage Test CBSE 10P', %s, TRUE, TRUE)
                ON CONFLICT (board, class_grade, subject, batch) DO UPDATE
                    SET group_invite_link = EXCLUDED.group_invite_link, is_active = TRUE, active = TRUE
                RETURNING id
                """,
                (grp_link,),
            )
            tmp_gid = cur.fetchone()["id"]
            cur.execute(
                """
                INSERT INTO whatsapp_consent_records (phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at)
                VALUES (%s, TRUE, FALSE, 'written_admission_form', NOW(), NOW())
                ON CONFLICT (phone) DO UPDATE SET consent_granted = TRUE, opt_out = FALSE, updated_at = NOW()
                """,
                (phone,),
            )

    class _FakeCursor:
        def __init__(self):
            self._rows = []

        def execute(self, sql, params=None):
            if "FROM public.students" in sql:
                self._rows = [(
                    fee_id, real_roll, 30000, 12000, None,
                    "Riya Staged", "10", "CBSE", phone, "Riya Parent", None,
                    "Regular Batch", None, None,
                )]
            elif "FROM public.student_subjects" in sql:
                self._rows = [("Physics",)]
            else:
                self._rows = []

        def fetchall(self):
            return self._rows

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    dm_live_payloads = []
    gc_creates = []
    wa_dispatches = []

    class _ProdSimDM(DocuMindClient):
        async def create_receipt(self, payload):
            # Let real production guard run first when Stage 2 is disabled or mock mode active
            if self.settings.documind_mode == "mock" or (not self.settings.documind_production_ack_enabled):
                return await super().create_receipt(payload)
            dm_live_payloads.append(dict(payload))
            doc_id = f"prod-doc-{uuid.uuid4().hex[:8]}"
            ack_no = f"IA-ACK-2026-{uuid.uuid4().hex[:4].upper()}"
            return {
                "mode": "live",
                "provider": "documind_ai",
                "queued": False,
                "mock_mode": False,
                "document_type": "PAYMENT_ACKNOWLEDGEMENT",
                "document_id": doc_id,
                "receipt_number": ack_no,
                "invoice_number": ack_no,
                "receipt_pdf_url": f"/api/v1/receipts/documents/{doc_id}/pdf",
                "invoice_pdf_url": f"/api/v1/receipts/documents/{doc_id}/pdf",
            }

        async def download_document_pdf(self, document_id, *, fallback_student=None):
            return b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF"

    class _ProdSimGC(GoogleContactsClient):
        async def sync_contact(self, name: str, raw_phone: str, enquiry_id=None):
            gc_creates.append({"name": name, "phone": raw_phone})
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                        VALUES (%s, %s, 'people/prod-stage-123', 'Saved to Google Contacts', NOW())
                        ON CONFLICT (phone) DO UPDATE
                            SET contact_name = EXCLUDED.contact_name,
                                resource_name = EXCLUDED.resource_name,
                                sync_status = EXCLUDED.sync_status,
                                synced_at = NOW()
                        """,
                        (raw_phone, name),
                    )
            return {"mode": "google_people_api", "status": "Saved to Google Contacts", "resource_name": "people/prod-stage-123"}

    class _ProdSimWA(WhatsAppClient):
        async def send_template_message(self, **kwargs):
            # Enforce real WHATSAPP_SEND_ENABLED gate when in remote_test/production mode
            if not self.settings.whatsapp_send_enabled:
                return await super().send_template_message(**kwargs)
            # Duplicate prevention via outbox
            idem_key = kwargs.get("idempotency_key")
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT id, status, wamid FROM whatsapp_outbox WHERE idempotency_key = %s LIMIT 1", (idem_key,))
                    ex = cur.fetchone()
                    if ex and ex["status"] in ("api_accepted", "delivered", "read", "sent", "needs_reconciliation"):
                        return {"status": "duplicate_prevented", "outbox_id": str(ex["id"]), "message_id": ex.get("wamid"), "template_name": kwargs["template_name"]}
            wa_dispatches.append(dict(kwargs))
            wamid = f"wamid.prod.{kwargs['template_name']}.{uuid.uuid4().hex[:8]}"
            out_id = self._record_outbox(
                idempotency_key=idem_key,
                ia_number=kwargs.get("ia_number"),
                masked_phone="+91******0000",
                template_name=kwargs["template_name"],
                body_params=kwargs.get("body_params") or [],
                document_id=kwargs.get("document_id"),
                status="api_accepted",
                wamid=wamid,
            )
            return {"status": "api_accepted", "outbox_id": out_id, "message_id": wamid, "template_name": kwargs["template_name"]}

    settings = get_settings()
    monkeypatch.setattr(settings, "test_mode", False)
    monkeypatch.setattr(settings, "geniecampus_payment_test_only", False)
    monkeypatch.setattr(settings, "documind_mode", "mock")
    monkeypatch.setattr(settings, "documind_academy_mock_mode", True)
    monkeypatch.setattr(settings, "documind_production_ack_enabled", False)
    monkeypatch.setattr(settings, "google_contacts_mode", "google_people_api")
    monkeypatch.setattr(settings, "google_contacts_production_enabled", False)
    monkeypatch.setattr(settings, "whatsapp_mode", "production")
    monkeypatch.setattr(settings, "whatsapp_send_enabled", False)

    try:
        # --- STAGE 1: Polling only (DocuMind mock/disabled, Contacts disabled, WA disabled) ---
        # Real student MUST NOT get a fake DM-ACK mock receipt; must queue into billing_queue as Pending Stage Activation!
        r_s1 = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                documind_client=_ProdSimDM(),
                contacts_client=None,
                whatsapp_client=_ProdSimWA(),
            )
        )
        assert r_s1["new_payments"] == 1
        assert r_s1["results"][0]["receipt_no"] is None
        assert r_s1["results"][0]["contact_sync_status"] == "Held (Acknowledgement Pending)"
        assert len(dm_live_payloads) == 0 and len(gc_creates) == 0 and len(wa_dispatches) == 0

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT status, retry_count, paused_reason FROM billing_queue WHERE ia_number = %s LIMIT 1", (real_roll,))
                bq = cur.fetchone()
                assert bq is not None and bq["status"] == "Pending Retry"
                assert "Stage 2" in (bq["paused_reason"] or "")

        # --- STAGE 2: Enable real DocuMind (Contacts & WA still disabled) ---
        monkeypatch.setattr(settings, "documind_mode", "live")
        monkeypatch.setattr(settings, "documind_academy_mock_mode", False)
        monkeypatch.setattr(settings, "documind_production_ack_enabled", True)

        r_s2 = asyncio.run(
            retry_due_billing_items(
                documind_client=_ProdSimDM(),
                contacts_client=None,
                whatsapp_client=_ProdSimWA(),
            )
        )
        assert r_s2["processed"] >= 1
        rec_item = next(x for x in r_s2["results"] if x.get("ia_number") == real_roll)
        assert rec_item["status"] == "recovered"
        assert rec_item["receipt_number"].startswith("IA-ACK-2026-")
        # Billing queue payload used PAYMENT_ACKNOWLEDGEMENT + observed IST timestamp (no payment_date/UPI)
        assert dm_live_payloads[0]["document_type"] == "PAYMENT_ACKNOWLEDGEMENT"
        assert "payment_date" not in dm_live_payloads[0]
        assert "payment_method" not in dm_live_payloads[0]
        assert dm_live_payloads[0]["payment_detection_timestamp"].endswith("IST")
        # Contact held durably in google_contacts_sync for Stage 3, WA PDF held as skipped_send_disabled for Stage 4!
        assert rec_item["onboarding_resume"]["contact_sync_status"] == "Held (Stage 3 Pending)"
        assert rec_item["onboarding_resume"]["whatsapp_pdf_status"] == "skipped_send_disabled"
        assert rec_item["onboarding_resume"]["whatsapp_invite_status"] == "held_contact_pending"

        # --- STAGE 3: Enable Google Contacts (WA still disabled) ---
        monkeypatch.setattr(settings, "google_contacts_production_enabled", True)
        r_s3 = asyncio.run(
            retry_failed_google_contacts(
                contacts_client=_ProdSimGC(),
                whatsapp_client=_ProdSimWA(),
                test_only=False,
            )
        )
        c_rec = next(x for x in r_s3 if x["ia_number"] == real_roll)
        assert c_rec["status"] == "Saved to Google Contacts"
        assert c_rec["whatsapp_invite_status"] == "skipped_send_disabled"
        assert len(gc_creates) == 1
        assert gc_creates[0]["name"] == "Riya Staged CBSE 10P 26-27"

        # --- STAGE 4: Enable Meta WhatsApp Sending ---
        monkeypatch.setattr(settings, "whatsapp_send_enabled", True)
        r_s4 = asyncio.run(
            reconcile_and_retry_whatsapp_outbox(
                documind_client=_ProdSimDM(),
                whatsapp_client=_ProdSimWA(),
            )
        )
        sent_for_stu = [x for x in r_s4["results"] if x.get("ia_number") == real_roll]
        sent_templates = {x["template_name"]: x["status"] for x in sent_for_stu}
        assert sent_templates.get("payment_acknowledgement") == "api_accepted"
        assert sent_templates.get("class_group_invitation") == "api_accepted"
        assert len(wa_dispatches) == 2

        # --- IDEMPOTENCY CHECK: Re-running all recovery sweeps sends ZERO duplicates! ---
        r_dup_bq = asyncio.run(retry_due_billing_items(documind_client=_ProdSimDM(), contacts_client=_ProdSimGC(), whatsapp_client=_ProdSimWA()))
        r_dup_gc = asyncio.run(retry_failed_google_contacts(contacts_client=_ProdSimGC(), whatsapp_client=_ProdSimWA(), test_only=False))
        r_dup_wa = asyncio.run(reconcile_and_retry_whatsapp_outbox(documind_client=_ProdSimDM(), whatsapp_client=_ProdSimWA()))
        assert not any(x.get("ia_number") == real_roll for x in r_dup_bq["results"])
        assert not any(x.get("ia_number") == real_roll for x in r_dup_gc)
        assert not any(x.get("ia_number") == real_roll for x in r_dup_wa["results"])
        assert len(dm_live_payloads) == 1 and len(gc_creates) == 1 and len(wa_dispatches) == 2
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM whatsapp_group_invite_log WHERE ia_number = %s", (real_roll,))
                cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (real_roll,))
                cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (phone,))
                cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (phone,))
                cur.execute("DELETE FROM payment_first_fee_seen WHERE remote_fee_id = %s", (fee_id,))
                cur.execute("DELETE FROM billing_queue WHERE ia_number = %s", (real_roll,))
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (real_roll,))
                cur.execute("DELETE FROM automation_logs WHERE ia_number = %s", (real_roll,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (real_roll,))
                cur.execute("DELETE FROM group_directory WHERE id = %s", (tmp_gid,))
                cur.execute(
                    """
                    UPDATE payment_first_sync_state
                    SET last_synced_fee_id = %s,
                        last_synced_payment_id = %s,
                        last_run_at = %s,
                        last_status = %s,
                        synced_count = %s
                    WHERE id = 1
                    """,
                    (
                        orig_sync["last_synced_fee_id"],
                        orig_sync["last_synced_payment_id"],
                        orig_sync["last_run_at"],
                        orig_sync["last_status"],
                        orig_sync["synced_count"],
                    ),
                )


def test_uncertain_whatsapp_reconciliation_bounded_retries_and_worker_resume(monkeypatch):
    syn_roll = f"IA-RETRY-{uuid.uuid4().hex[:6].upper()}"
    syn_phone = f"+9194{str(uuid.uuid4().int)[:8]}"
    uncertain_wamid = f"wamid.uncertain.{uuid.uuid4().hex[:10]}"
    idem_uncertain = f"wa-ack:{syn_roll}:uncertain"
    idem_fail = f"wa-ack:{syn_roll}:fail"

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students (
                    ia_number, student_name, parent_name, class_grade, board, subjects, academic_year,
                    parent_phone, gross_fee, discount_amount, agreed_fee, paid_amount,
                    total_terms, admission_status, payment_status, onboarding_status,
                    documind_document_id, documind_receipt_no, whatsapp_consent, is_historical
                )
                VALUES (%s, 'Reconcile Student', 'Reconcile Parent', '10', 'ICSE', ARRAY['Physics'], '26-27',
                        %s, 30000, 0, 30000, 12000, 3, 'Converted', 'Partial', 'Completed',
                        'mock-doc-recon', 'MOCK-ACK-RECON', TRUE, FALSE)
                RETURNING id
                """,
                (syn_roll, syn_phone),
            )
            stu_id = cur.fetchone()["id"]
            cur.execute(
                """
                INSERT INTO payments (student_id, ia_number, installment_no, amount, payment_method, transaction_ref, verified, documind_document_id, documind_receipt_no)
                VALUES (%s, %s, 1, 12000, 'Cumulative Fee Sync', %s, TRUE, 'mock-doc-recon', 'MOCK-ACK-RECON')
                """,
                (stu_id, syn_roll, f"FEE-ACK-9999-0-TO-12000-{syn_roll}"),
            )
            cur.execute(
                """
                INSERT INTO whatsapp_consent_records (phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at)
                VALUES (%s, TRUE, FALSE, 'reconcile_test', NOW(), NOW())
                ON CONFLICT (phone) DO UPDATE SET consent_granted = TRUE, opt_out = FALSE
                """,
                (syn_phone,),
            )
            # 1. Uncertain timeout row (has wamid, waiting for webhook reconciliation)
            cur.execute(
                """
                INSERT INTO whatsapp_outbox (idempotency_key, ia_number, masked_phone, template_name, body_params, document_id, status, wamid, retry_count)
                VALUES (%s, %s, '+91******0000', 'payment_acknowledgement', %s::jsonb, 'mock-doc-recon', 'needs_reconciliation', %s, 1)
                """,
                (idem_uncertain, syn_roll, json.dumps(["Parent", "MOCK-ACK-RECON", "Student", syn_roll, "12,000.00", "18,000.00", "To Be Scheduled"]), uncertain_wamid),
            )
            # 2. Failed row at retry_count = 4 (one more failure hits MAX_WHATSAPP_RETRIES=5 -> failed_permanent)
            cur.execute(
                """
                INSERT INTO whatsapp_outbox (idempotency_key, ia_number, masked_phone, template_name, body_params, document_id, status, retry_count, next_retry_at)
                VALUES (%s, %s, '+91******0000', 'payment_acknowledgement', %s::jsonb, 'mock-doc-recon', 'failed', 4, NOW() - INTERVAL '1 minute')
                """,
                (idem_fail, syn_roll, json.dumps(["Parent", "MOCK-ACK-RECON", "Student", syn_roll, "12,000.00", "18,000.00", "To Be Scheduled"])),
            )

    class _FailingWA(WhatsAppClient):
        def __init__(self):
            super().__init__()
            self.calls = []

        async def send_template_message(self, **kwargs):
            self.calls.append(kwargs["idempotency_key"])
            return {"status": "failed", "error": "simulated transient 503"}

    settings = get_settings()
    monkeypatch.setattr(settings, "documind_mode", "mock")
    monkeypatch.setattr(settings, "whatsapp_mode", "mock")
    monkeypatch.setattr(settings, "whatsapp_send_enabled", True)

    try:
        # Step A: No webhook yet -> uncertain row is NOT retried; failed row at retry 4 -> failed_permanent!
        wa_fail = _FailingWA()
        r1 = asyncio.run(reconcile_and_retry_whatsapp_outbox(documind_client=DocuMindClient(), whatsapp_client=wa_fail))
        assert r1["reconciled"] == 0
        assert r1["still_needs_reconciliation"] >= 1
        assert idem_uncertain not in wa_fail.calls
        assert idem_fail in wa_fail.calls

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM whatsapp_outbox WHERE idempotency_key = %s", (idem_fail,))
                assert cur.fetchone()["status"] == "failed_permanent"
                # Now simulate Meta webhook arriving with 'delivered' for uncertain_wamid
                cur.execute(
                    "INSERT INTO whatsapp_webhook_events (event_key, wamid, status, raw_payload_masked) VALUES (%s, %s, 'delivered', '{}'::jsonb)",
                    (f"st:{uncertain_wamid}:delivered:999", uncertain_wamid),
                )

        # Step B: Reconcile sweep updates needs_reconciliation -> delivered with ZERO outbound retries!
        wa_fail2 = _FailingWA()
        r2 = asyncio.run(reconcile_and_retry_whatsapp_outbox(documind_client=DocuMindClient(), whatsapp_client=wa_fail2))
        assert r2["reconciled"] >= 1
        assert len(wa_fail2.calls) == 0  # Neither uncertain nor failed_permanent retried!
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM whatsapp_outbox WHERE idempotency_key = %s", (idem_uncertain,))
                assert cur.fetchone()["status"] == "delivered"

        # Step C: Worker execute_job('post_receipt_onboarding') works cleanly with unified signature
        # and delivers PDF even when ICSE Class 10 has no active group link, while durably
        # storing 'pending_group_configuration' so configuring a real group link later auto-sends once!
        monkeypatch.setattr(settings, "google_contacts_mode", "mock")
        monkeypatch.setattr(settings, "google_contacts_production_enabled", True)
        asyncio.run(
            execute_job(
                {
                    "id": 999999,
                    "job_type": "post_receipt_onboarding",
                    "ia_number": syn_roll,
                    "payload": {"is_first_payment": True},
                }
            )
        )
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status FROM whatsapp_group_invite_log WHERE ia_number = %s",
                    (syn_roll,),
                )
                inv_row = cur.fetchone()
                assert inv_row is not None and inv_row["status"] == "pending_group_configuration"

        # Now staff configures a real ICSE Class 10 Physics group via /api/v1/groups -> pending invite auto-processes!
        from fastapi.testclient import TestClient
        from api.main import app
        from api.security import create_access_token
        from services.payment_first_sync_service import process_pending_group_invitations

        admin_hdr = {"Authorization": f"Bearer {create_access_token('admin', 'admin')}"}
        tc = TestClient(app)
        real_grp_link = f"https://chat.whatsapp.com/RealICSE10P{uuid.uuid4().hex[:6]}"
        r_grp = tc.post(
            "/api/v1/groups",
            headers=admin_hdr,
            json={
                "board": "ICSE",
                "class_grade": "10",
                "subject": "Physics",
                "batch": "26-27",
                "group_name": "ICSE 10 Physics 26-27 Test",
                "group_invite_link": real_grp_link,
                "is_active": True,
            },
        )
        assert r_grp.status_code == 200
        tmp_gid = r_grp.json()["group"]["id"]
        try:
            # Verify pending invitation was processed once & marked sent, and repeating never duplicates
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT status FROM whatsapp_group_invite_log WHERE ia_number = %s",
                        (syn_roll,),
                    )
                    assert cur.fetchone()["status"] == "sent"
            r_pend_dup = asyncio.run(process_pending_group_invitations())
            assert not any(x.get("ia_number") == syn_roll for x in r_pend_dup["results"])
        finally:
            tc.delete(f"/api/v1/groups/{tmp_gid}", headers=admin_hdr)
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM whatsapp_group_invite_log WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM whatsapp_webhook_events WHERE wamid = %s", (uncertain_wamid,))
                cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (syn_phone,))
                cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (syn_phone,))
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (syn_roll,))


def test_google_contacts_create_performs_api_readback_verification(monkeypatch):
    from unittest.mock import patch
    import httpx
    from integrations.google_contacts import GoogleContactsClient

    phone = f"+9193{str(uuid.uuid4().int)[:8]}"
    calls = []

    class _FakeResp:
        def __init__(self, payload, status_code=200):
            self._payload = payload
            self.status_code = status_code

        def json(self):
            return self._payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError(
                    "err", request=httpx.Request("GET", "https://example.com"), response=self
                )

    class _FakeAsyncClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def request(self, method, url, **kwargs):
            calls.append((method, url))
            if "searchContacts" in url:
                return _FakeResp({"results": []})
            if "createContact" in url:
                return _FakeResp({"resourceName": "people/c999888777"})
            if "people/c999888777" in url:
                return _FakeResp(
                    {
                        "resourceName": "people/c999888777",
                        "names": [{"displayName": "Arjun CBSE 10P 26-27"}],
                        "phoneNumbers": [{"value": phone}],
                    }
                )
            return _FakeResp({})

    settings = get_settings()
    monkeypatch.setattr(settings, "google_contacts_mode", "google_people_api")
    gc = GoogleContactsClient()
    monkeypatch.setattr(gc, "_get_access_token", lambda: asyncio.sleep(0, result="dummy-oauth-tok"))

    with patch("integrations.google_contacts.httpx.AsyncClient", _FakeAsyncClient):
        try:
            res = asyncio.run(gc.sync_contact("Arjun CBSE 10P 26-27", phone))
            assert res["status"] == "Saved to Google Contacts"
            assert res["resource_name"] == "people/c999888777"
            assert ("GET", "https://people.googleapis.com/v1/people/c999888777") in calls
        finally:
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (phone,))
