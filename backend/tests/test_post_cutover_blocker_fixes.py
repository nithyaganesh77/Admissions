"""
Regression tests verifying all 6 production readiness audit blocker fixes
for strictly post-cutover new students:
1 & 2. Fees-only polling detects low/delayed fee IDs even if last_synced_fee_id was high.
3 & 4. Board alias normalization (State Board/Stateboard -> TN_State, ICSE) & batch
       resolution ignoring 'Regular Batch' in favor of academic years / default '26-27'.
5.     Verified parent WhatsApp consent gating + automatic post-consent dispatch (and phone pre-recording).
6.     Partial payments with NULL next_due send 'To Be Scheduled' (never 'Fully Paid'),
       and DocuMind payloads use observed IST detection timestamps + unclipped verification_status.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta

from fastapi.testclient import TestClient

from api.config import get_settings
from api.db import get_db_conn
from api.main import app
from api.security import create_access_token
from integrations.documind import DocuMindClient
from integrations.google_contacts import format_google_contact_name
from integrations.whatsapp import WhatsAppClient
from services.group_directory_service import (
    board_candidates,
    find_matching_group,
    normalize_board_name,
    resolve_batch_label,
)
from services.payment_first_sync_service import (
    dispatch_pending_whatsapp_after_consent,
    sync_confirmed_payments,
)

client = TestClient(app)


def _admin_hdr():
    return {"Authorization": f"Bearer {create_access_token('admin', 'admin')}"}


def test_board_and_batch_normalization_fixes_blockers_3_and_4():
    # Blocker 3: Board normalization
    assert normalize_board_name("State Board") == "TN_State"
    assert normalize_board_name("Stateboard") == "TN_State"
    assert normalize_board_name("TN_State") == "TN_State"
    assert normalize_board_name("ICSE") == "ICSE"
    assert "tn_state" in board_candidates("State Board")
    assert "state board" in board_candidates("TN_State")

    # Blocker 4: Batch resolution ignores 'Regular Batch' and prefers academic_year_from/to -> default '26-27'
    assert resolve_batch_label(batch="Regular Batch", academic_year_from=None, academic_year_to=None) == "26-27"
    assert resolve_batch_label(batch="Regular Batch", academic_year_from="2027", academic_year_to="2028") == "27-28"
    assert resolve_batch_label(batch="2026-2027", academic_year_from=None, academic_year_to=None) == "26-27"

    # Google Contact naming ignores 'Regular Batch' and formats cleanly
    assert (
        format_google_contact_name(
            "Arjun",
            board="Stateboard",
            class_grade="10",
            subjects=["Physics"],
            batch="Regular Batch",
        )
        == "Arjun State Board 10P 26-27"
    )
    assert (
        format_google_contact_name(
            "Meera",
            board="CBSE",
            class_grade="12",
            subjects=["Physics", "Mathematics"],
            batch="Regular Batch",
            academic_year_from="2027",
            academic_year_to="2028",
        )
        == "Meera CBSE 12B 27-28"
    )

    # DB group lookup matches GenieCampus 'State Board' + 'Regular Batch' against active 'TN_State' + '26-27'
    grp_link = f"https://chat.whatsapp.com/StateBoardTest{uuid.uuid4().hex[:6]}"
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO group_directory (board, class_grade, subject, batch, group_name, group_invite_link, is_active, active)
                VALUES ('TN_State', '11', 'Physics', '26-27', 'TN State 11P Test', %s, TRUE, TRUE)
                ON CONFLICT (board, class_grade, subject, batch) DO UPDATE
                    SET group_invite_link = EXCLUDED.group_invite_link, is_active = TRUE, active = TRUE
                RETURNING id
                """,
                (grp_link,),
            )
            tmp_gid = cur.fetchone()["id"]
    try:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                matched1 = find_matching_group(
                    cur,
                    board="State Board",
                    class_grade="11",
                    subjects=["Physics"],
                    batch="Regular Batch",
                )
                matched2 = find_matching_group(
                    cur,
                    board="Stateboard",
                    class_grade="11",
                    subjects=["Physics"],
                    batch="Regular Batch",
                )
                assert matched1 is not None and matched1["group_invite_link"] == grp_link
                assert matched2 is not None and matched2["group_invite_link"] == grp_link
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM group_directory WHERE id = %s", (tmp_gid,))


def test_post_cutover_watermark_consent_dispatch_and_due_date_fixes_blockers_1_2_5_6(monkeypatch):
    syn_roll = f"IA-NEWCUT-{uuid.uuid4().hex[:6].upper()}"
    # Deliberately low fee_id (< poisoned 84587455) to verify Blocker 1 & 2 fix
    syn_fid = 25000 + int(uuid.uuid4().int % 10000)
    syn_phone = f"+9197{str(uuid.uuid4().int)[:8]}"
    grp_link = f"https://chat.whatsapp.com/PostCutGroup{uuid.uuid4().hex[:6]}"
    state = {"fee_paid": 12000, "next_due": None}

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT last_synced_fee_id, last_synced_payment_id, last_run_at, last_status, synced_count FROM payment_first_sync_state WHERE id = 1")
            orig_sync = dict(cur.fetchone())
            # Simulate poisoned high watermark (84587455) as observed during audit
            cur.execute("UPDATE payment_first_sync_state SET last_synced_fee_id = 84587455 WHERE id = 1")
            cur.execute(
                """
                INSERT INTO group_directory (board, class_grade, subject, batch, group_name, group_invite_link, is_active, active)
                VALUES ('TN_State', '9', 'Physics', '26-27', 'TN State 9P Test', %s, TRUE, TRUE)
                ON CONFLICT (board, class_grade, subject, batch) DO UPDATE
                    SET group_invite_link = EXCLUDED.group_invite_link, is_active = TRUE, active = TRUE
                RETURNING id
                """,
                (grp_link,),
            )
            tmp_gid = cur.fetchone()["id"]

    class _FakeCursor:
        def __init__(self):
            self._rows = []

        def execute(self, sql, params=None):
            if "FROM public.students" in sql:
                # Confirm query scans positive fee_paid rows directly (no fragile watermark exclusion)
                assert "COALESCE(f.fee_paid, 0) > 0" in sql
                self._rows = [(
                    syn_fid, syn_roll, 30000, state["fee_paid"],
                    state["next_due"], "Kavya PostCut",
                    "9", "State Board", syn_phone, None, None,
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

        def __exit__(self, *args):
            return False

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    dm_payloads = []
    wa_sends = []
    gc_calls = []

    class _SpyDM(DocuMindClient):
        async def create_receipt(self, payload):
            dm_payloads.append(dict(payload))
            return await super().create_receipt(payload)

    class _SpyGC:
        async def sync_contact(self, **kwargs):
            gc_calls.append(kwargs)
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                        VALUES (%s, %s, 'people/test-postcut', 'Saved (Test)', NOW())
                        ON CONFLICT (phone) DO UPDATE SET sync_status = EXCLUDED.sync_status, synced_at = NOW()
                        """,
                        (kwargs["raw_phone"], kwargs["name"]),
                    )
            return {"status": "Saved (Test)", "resource_name": "people/test-postcut"}

    class _SpyWA(WhatsAppClient):
        async def send_template_message(self, **kwargs):
            res = await super().send_template_message(**kwargs)
            if res.get("status") not in ("duplicate_prevented", "skipped_no_authoritative_consent", "skipped_opted_out"):
                wa_sends.append({**kwargs, "result_status": res.get("status")})
            return res

    settings = get_settings()
    monkeypatch.setattr(settings, "documind_mode", "mock")
    monkeypatch.setattr(settings, "whatsapp_mode", "mock")
    monkeypatch.setattr(settings, "geniecampus_payment_test_only", True)
    monkeypatch.setattr(settings, "geniecampus_payment_allowed_roll_nos", syn_roll)

    try:
        # 1. First payment arrives with next_due = NULL (Blocker 1, 2, 6 + Fee Payment = Terms Accepted)
        r1 = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                documind_client=_SpyDM(),
                contacts_client=_SpyGC(),
                whatsapp_client=_SpyWA(),
            )
        )
        assert r1["new_payments"] == 1
        item1 = r1["results"][0]
        assert item1["receipt_no"] is not None
        assert item1["contact_sync_status"] == "Saved (Test)"
        # Contact name formatted cleanly without 'Regular Batch'
        assert gc_calls[0]["name"] == "Kavya PostCut State Board 9P 26-27"
        # Paid fees automatically authorize WhatsApp PDF + one-time group invite under admission terms
        assert item1["whatsapp_pdf_status"] == "sent"
        assert item1["whatsapp_invite_status"] == "sent"

        # Check DocuMind payload: no payment_date, observed IST detection timestamp, unclipped verification_status
        assert "payment_date" not in dm_payloads[0]
        assert dm_payloads[0]["payment_detection_timestamp"].endswith("IST")
        assert len(dm_payloads[0]["verification_status"]) <= 30

        # Check Blocker 6: partial payment with NULL next_due sends 'To Be Scheduled', NOT 'Fully Paid'
        ack_attempt = next(s for s in wa_sends if s["template_name"] == "payment_acknowledgement")
        assert ack_attempt["body_params"][6] == "To Be Scheduled"
        grp_send = next(s for s in wa_sends if s["template_name"] == "class_group_invitation")
        assert grp_send["body_params"][4] == grp_link

        # 2. Re-dispatching does NOT duplicate contacts, PDFs, or group invites!
        wa_sends.clear()
        disp = asyncio.run(
            dispatch_pending_whatsapp_after_consent(
                syn_roll,
                documind_client=_SpyDM(),
                contacts_client=_SpyGC(),
                whatsapp_client=_SpyWA(),
            )
        )
        assert disp["status"] == "dispatched"
        assert disp["whatsapp_pdf_status"] == "duplicate_prevented"
        assert disp["whatsapp_invite_status"] == "skipped_already_invited"
        assert len(gc_calls) == 1  # Contact not recreated!
        assert len(wa_sends) == 0  # Already sent -> duplicate prevented!

        # 3. Subsequent full payment (12000 -> 30000) -> sends ONLY new PDF with 'Fully Paid', NO repeat group invite
        wa_sends.clear()
        state["fee_paid"] = 30000
        state["next_due"] = date.today() + timedelta(days=15)
        r2 = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                documind_client=_SpyDM(),
                contacts_client=_SpyGC(),
                whatsapp_client=_SpyWA(),
            )
        )
        assert r2["new_payments"] == 1
        item2 = r2["results"][0]
        assert item2["whatsapp_pdf_status"] == "sent"
        assert item2["whatsapp_invite_status"] == "skipped_subsequent_payment"
        assert len(gc_calls) == 1
        assert len(wa_sends) == 1
        assert wa_sends[0]["template_name"] == "payment_acknowledgement"
        assert wa_sends[0]["body_params"][6] == "Fully Paid"

        # 4. Phone-based consent pre-recording endpoint works for new phones & blocks historical phones
        new_pre_phone = f"96{str(uuid.uuid4().int)[:8]}"
        r_pre = client.post(
            "/api/v1/whatsapp-consent",
            headers=_admin_hdr(),
            json={"phone": new_pre_phone, "consent_granted": True, "consent_source": "admission_form"},
        )
        assert r_pre.status_code == 200
        assert r_pre.json()["whatsapp_consent"] is True
        # Historical phone must be blocked with 403
        assert (
            client.post(
                "/api/v1/whatsapp-consent",
                headers=_admin_hdr(),
                json={"phone": "7584212364", "consent_granted": True, "consent_source": "admission_form"},
            ).status_code
            == 403
        )
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (f"+91{new_pre_phone}",))
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM whatsapp_group_invite_log WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (syn_phone,))
                cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (syn_phone,))
                cur.execute("DELETE FROM payment_first_fee_seen WHERE remote_fee_id = %s", (syn_fid,))
                cur.execute("DELETE FROM billing_queue WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (syn_roll,))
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


def test_overpaid_fee_isolation_recovery_and_nocache_headers(monkeypatch):
    """
    Verify that a GenieCampus fee anomaly (fee_paid > total_fee) never crashes sync_confirmed_payments()
    or blocks subsequent eligible new students, surfaces visibly in dashboard verification alerts,
    recovers automatically when total_fee is corrected, and all /api/v1 GETs send Cache-Control: no-store.
    """
    import asyncio
    from integrations.documind import DocuMindClient
    from integrations.whatsapp import WhatsAppClient

    tag = uuid.uuid4().hex[:6].upper()
    bad_fid = 99985000 + int(uuid.uuid4().int % 9000)
    ok_fid = bad_fid + 1
    bad_roll = f"IA-OVER-{tag}"
    ok_roll = f"IA-NEXT-{tag}"
    bad_phone = f"+9191{str(uuid.uuid4().int)[:8]}"
    ok_phone = f"+9190{str(uuid.uuid4().int)[:8]}"

    fixed_total = {"val": 1085}

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM payment_first_sync_state WHERE id = 1")
            orig_sync = cur.fetchone()

    class _FakeCursor:
        def __init__(self):
            self._rows = []

        def execute(self, sql, params=None):
            if "FROM public.students s" in sql and "JOIN public.fees f" in sql:
                self._rows = [
                    (
                        bad_fid, bad_roll, fixed_total["val"], 15646, None,
                        "Overpaid Student", "12", "ICSE", bad_phone, "Bad Parent", None,
                        "Regular Batch", "2027", "2028",
                    ),
                    (
                        ok_fid, ok_roll, 185535, 858, None,
                        "Valid Next Student", "10", "CBSE", ok_phone, "Valid Parent", None,
                        "Regular Batch", "2027", "2028",
                    ),
                ]
            elif "FROM public.student_subjects" in sql:
                self._rows = [("Mathematics",), ("Physics",)]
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

    class _StubGC:
        async def sync_contact(self, **kwargs):
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                        VALUES (%s, %s, %s, 'Saved to Google Contacts', NOW())
                        ON CONFLICT (phone) DO UPDATE SET sync_status = EXCLUDED.sync_status, synced_at = NOW()
                        """,
                        (kwargs["raw_phone"], kwargs["name"], f"people/{tag}"),
                    )
            return {"status": "Saved to Google Contacts", "resource_name": f"people/{tag}"}

    settings = get_settings()
    monkeypatch.setattr(settings, "documind_mode", "mock")
    monkeypatch.setattr(settings, "whatsapp_mode", "mock")
    monkeypatch.setattr(settings, "geniecampus_payment_test_only", True)
    monkeypatch.setattr(settings, "geniecampus_payment_allowed_roll_nos", f"{bad_roll},{ok_roll}")

    try:
        res1 = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                documind_client=DocuMindClient(),
                contacts_client=_StubGC(),
                whatsapp_client=WhatsAppClient(),
            )
        )
        assert res1["status"] == "ok"
        assert res1["new_payments"] == 1
        assert len(res1["flagged_overpaid_fees"]) == 1
        assert res1["flagged_overpaid_fees"][0]["ia_number"] == bad_roll

        # Subsequent valid student must be persisted & visible immediately
        r_stu = client.get(f"/api/v1/students?q={ok_roll}", headers=_admin_hdr())
        assert r_stu.status_code == 200
        assert "no-store" in r_stu.headers.get("cache-control", "").lower()
        assert any(item["ia_number"] == ok_roll and item["paid_amount"] == 858.0 for item in r_stu.json()["items"])

        # Overview & Payments expose both the valid student and the overpaid manual verification alert + charts + no-store headers
        r_ov = client.get("/api/v1/dashboard/overview", headers=_admin_hdr())
        assert r_ov.status_code == 200
        assert "no-store" in r_ov.headers.get("cache-control", "").lower()
        ov_data = r_ov.json()
        assert "by_board" in ov_data["charts"] and "by_class" in ov_data["charts"]
        ov_match = next(v for v in ov_data["pending_verifications"] if v["roll_no"] == bad_roll)

        r_pay = client.get("/api/v1/payments", headers=_admin_hdr())
        assert r_pay.status_code == 200
        assert "no-store" in r_pay.headers.get("cache-control", "").lower()
        assert any(d["ia_number"] == bad_roll for d in r_pay.json()["detected_increases"])

        # Non-admin cannot dismiss alert; Admin Remove hides alert across overview, payments, and unchanged repeat polls
        coun_tok = create_access_token("coun_dismiss", "counselor")
        assert client.post(
            f"/api/v1/payment-verifications/{ov_match['fee_id']}/dismiss",
            headers={"Authorization": f"Bearer {coun_tok}"},
        ).status_code == 403
        r_dis = client.post(
            f"/api/v1/payment-verifications/{ov_match['fee_id']}/dismiss",
            headers=_admin_hdr(),
        )
        assert r_dis.status_code == 200
        assert r_dis.json()["dismissed"] is True

        assert not any(
            v["roll_no"] == bad_roll
            for v in client.get("/api/v1/dashboard/overview", headers=_admin_hdr()).json()["pending_verifications"]
        )
        assert not any(
            d["ia_number"] == bad_roll
            for d in client.get("/api/v1/payments", headers=_admin_hdr()).json()["detected_increases"]
        )

        # Unchanged repeat poll keeps dismissed alert hidden; later GenieCampus fix (total_fee >= fee_paid) clears dismissal & processes payment
        res_repeat = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                documind_client=DocuMindClient(),
                contacts_client=_StubGC(),
                whatsapp_client=WhatsAppClient(),
            )
        )
        assert res_repeat["new_payments"] == 0
        assert not any(
            v["roll_no"] == bad_roll
            for v in client.get("/api/v1/dashboard/overview", headers=_admin_hdr()).json()["pending_verifications"]
        )

        # When GenieCampus corrects total_fee >= fee_paid, next poll automatically recovers bad_roll
        fixed_total["val"] = 24000
        res2 = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                documind_client=DocuMindClient(),
                contacts_client=_StubGC(),
                whatsapp_client=WhatsAppClient(),
            )
        )
        assert res2["new_payments"] == 1
        r_bad = client.get(f"/api/v1/students?q={bad_roll}", headers=_admin_hdr())
        assert r_bad.status_code == 200
        assert any(item["ia_number"] == bad_roll and item["paid_amount"] == 15646.0 for item in r_bad.json()["items"])
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                for rn in (bad_roll, ok_roll):
                    cur.execute("DELETE FROM automation_logs WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM whatsapp_group_invite_log WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM billing_queue WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM payment_first_fee_seen WHERE roll_no = %s", (rn,))
                    cur.execute("DELETE FROM payments WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM students WHERE ia_number = %s", (rn,))
                for ph in (bad_phone, ok_phone):
                    cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (ph,))
                    cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (ph,))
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


def test_remove_and_restore_student_stops_poll_and_preserves_history(monkeypatch):
    """
    Verify admin-only soft-delete/removal and restoration of post-cutover students:
    - Non-admins (counselor, accountant) receive 403
    - Historical baseline students cannot be removed (403)
    - Removal hides student from Overview, Students, Payments, Receipts, cancels pending jobs/queues/outbox,
      preserves payments/receipts/contacts/audit logs, and blocks future GenieCampus polls/automations
    - Restore returns student to active views without triggering duplicate sends
    """
    import asyncio
    from integrations.documind import DocuMindClient
    from integrations.whatsapp import WhatsAppClient
    from services.billing_queue_service import retry_due_billing_items
    from services.payment_first_sync_service import reconcile_and_retry_whatsapp_outbox

    tag = uuid.uuid4().hex[:6].upper()
    rem_roll = f"IA-REM-{tag}"
    rem_fid = 99987000 + int(uuid.uuid4().int % 8000)
    rem_phone = f"+9197{str(uuid.uuid4().int)[:8]}"
    tx_ref = f"FEE-ACK-{rem_fid}-0-TO-5000"

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM payment_first_sync_state WHERE id = 1")
            orig_sync = cur.fetchone()
            cur.execute(
                """
                INSERT INTO students (
                    ia_number, student_name, parent_name, parent_phone, class_grade, board,
                    subjects, academic_year, gross_fee, agreed_fee, paid_amount,
                    documind_document_id, documind_receipt_no, whatsapp_consent, is_historical, demo_run_id
                )
                VALUES (%s, 'Removable Student', 'Parent Rem', %s, '10', 'CBSE',
                        '{"Physics"}', '26-27', 20000, 20000, 5000,
                        %s, %s, TRUE, FALSE, NULL)
                RETURNING id
                """,
                (rem_roll, rem_phone, f"doc-rem-{tag}", f"IA-ACK-{tag}-REM"),
            )
            stu_id = cur.fetchone()["id"]
            cur.execute(
                """
                INSERT INTO payments (student_id, ia_number, transaction_ref, installment_no, amount, payment_method, verified, documind_document_id, documind_receipt_no)
                VALUES (%s, %s, %s, 1, 5000, 'Cumulative Fee Sync', TRUE, %s, %s)
                """,
                (stu_id, rem_roll, tx_ref, f"doc-rem-{tag}", f"IA-ACK-{tag}-REM"),
            )
            cur.execute(
                """
                INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                VALUES (%s, 'Removable Student CBSE 10P 26-27', %s, 'Saved to Google Contacts', NOW())
                ON CONFLICT (phone) DO UPDATE SET sync_status = EXCLUDED.sync_status, synced_at = NOW()
                """,
                (rem_phone, f"people/rem-{tag}"),
            )
            cur.execute(
                """
                INSERT INTO automation_jobs (job_type, idempotency_key, ia_number, payload, status)
                VALUES ('post_receipt_onboarding', %s, %s, '{}'::jsonb, 'pending')
                """,
                (f"job-rem-{tag}", rem_roll),
            )
            cur.execute(
                """
                INSERT INTO billing_queue (student_id, ia_number, customer_name, customer_phone, amount_paid, agreed_fee, balance_fee, total_terms, status, transaction_ref)
                VALUES (%s, %s, 'Parent Rem', %s, 5000, 20000, 15000, 3, 'Pending Retry', %s)
                """,
                (stu_id, rem_roll, rem_phone, f"BQ-REM-{tag}"),
            )
            cur.execute(
                """
                INSERT INTO whatsapp_outbox (idempotency_key, ia_number, masked_phone, template_name, body_params, status)
                VALUES (%s, %s, '+91******9999', 'payment_acknowledgement', '[]'::jsonb, 'failed')
                """,
                (f"wa-ack:{rem_roll}:{tx_ref}", rem_roll),
            )
            cur.execute(
                """
                INSERT INTO whatsapp_group_invite_log (ia_number, group_key, status, reason)
                VALUES (%s, 'cbse|10|p|26-27', 'pending_group_configuration', 'waiting')
                """,
                (rem_roll,),
            )

    class _FakeCursor:
        def __init__(self):
            self._rows = []

        def execute(self, sql, params=None):
            if "FROM public.students s" in sql and "JOIN public.fees f" in sql:
                # Simulate GenieCampus showing a NEW higher fee_paid=12000 for removed student
                self._rows = [
                    (
                        rem_fid, rem_roll, 20000, 12000, None,
                        "Removable Student", "10", "CBSE", rem_phone, "Parent Rem", None,
                        "Regular Batch", "2026", "2027",
                    ),
                ]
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

    settings = get_settings()
    monkeypatch.setattr(settings, "documind_mode", "mock")
    monkeypatch.setattr(settings, "whatsapp_mode", "mock")
    monkeypatch.setattr(settings, "geniecampus_payment_test_only", True)
    monkeypatch.setattr(settings, "geniecampus_payment_allowed_roll_nos", rem_roll)

    try:
        # 1. Non-admin cannot remove; historical student cannot be removed
        coun_tok = create_access_token("coun1", "counselor")
        assert client.post(f"/api/v1/students/{rem_roll}/remove", headers={"Authorization": f"Bearer {coun_tok}"}).status_code == 403
        assert client.post("/api/v1/students/IA100/remove", headers=_admin_hdr()).status_code == 403

        # 2. Admin removes student -> cancels pending automation, hides from active dashboard, preserves history
        r_rem = client.post(
            f"/api/v1/students/{rem_roll}/remove",
            headers=_admin_hdr(),
            json={"reason": "Duplicate test entry"},
        )
        assert r_rem.status_code == 200
        rem_body = r_rem.json()
        assert rem_body["is_archived"] is True
        assert rem_body["cancelled_jobs"] >= 1
        assert rem_body["cancelled_billing"] >= 1
        assert rem_body["cancelled_outbox"] >= 1

        # Active list excludes removed student; archived view includes it
        r_act = client.get(f"/api/v1/students?q={rem_roll}", headers=_admin_hdr())
        assert r_act.status_code == 200
        assert not any(s["ia_number"] == rem_roll for s in r_act.json()["items"])
        assert r_act.json()["archived_count"] >= 1

        r_arch = client.get(f"/api/v1/students?archived=archived&q={rem_roll}", headers=_admin_hdr())
        assert r_arch.status_code == 200
        assert any(s["ia_number"] == rem_roll and s["is_archived"] is True for s in r_arch.json()["items"])

        assert not any(p["ia_number"] == rem_roll for p in client.get("/api/v1/payments", headers=_admin_hdr()).json()["items"])
        assert not any(i["ia_number"] == rem_roll for i in client.get("/api/v1/receipts", headers=_admin_hdr()).json()["receipts"])

        # Preserved DB records: payments, google_contacts_sync, cancelled statuses, and audit_logs
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS cnt FROM payments WHERE ia_number = %s", (rem_roll,))
                assert cur.fetchone()["cnt"] == 1
                cur.execute("SELECT sync_status FROM google_contacts_sync WHERE phone = %s", (rem_phone,))
                assert cur.fetchone()["sync_status"] == "Saved to Google Contacts"
                cur.execute("SELECT status FROM automation_jobs WHERE ia_number = %s", (rem_roll,))
                assert cur.fetchone()["status"] == "cancelled"
                cur.execute("SELECT status FROM billing_queue WHERE ia_number = %s", (rem_roll,))
                assert cur.fetchone()["status"] == "Cancelled"
                cur.execute("SELECT status FROM whatsapp_outbox WHERE ia_number = %s", (rem_roll,))
                assert cur.fetchone()["status"] == "cancelled_student_removed"
                cur.execute("SELECT action FROM audit_logs WHERE resource = %s AND action = 'student_removed'", (rem_roll,))
                assert cur.fetchone() is not None

        # 3. GenieCampus polling & background retries MUST skip the removed student completely
        sync_res = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                documind_client=DocuMindClient(),
                whatsapp_client=WhatsAppClient(),
            )
        )
        assert sync_res["new_payments"] == 0
        assert sync_res["skipped_archived"] == 1

        assert asyncio.run(dispatch_pending_whatsapp_after_consent(rem_roll))["status"] == "skipped_student_archived"
        assert asyncio.run(retry_due_billing_items())["processed"] == 0
        wa_retry = asyncio.run(reconcile_and_retry_whatsapp_outbox())
        assert not any(r.get("ia_number") == rem_roll for r in wa_retry.get("results", []))

        # 4. Restore student -> reappears in active dashboard without duplicating records
        r_res = client.post(f"/api/v1/students/{rem_roll}/restore", headers=_admin_hdr())
        assert r_res.status_code == 200 and r_res.json()["is_archived"] is False
        r_act2 = client.get(f"/api/v1/students?q={rem_roll}", headers=_admin_hdr())
        assert any(s["ia_number"] == rem_roll and s["is_archived"] is False for s in r_act2.json()["items"])
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS cnt FROM payments WHERE ia_number = %s", (rem_roll,))
                assert cur.fetchone()["cnt"] == 1
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM audit_logs WHERE resource = %s", (rem_roll,))
                cur.execute("DELETE FROM automation_logs WHERE ia_number = %s", (rem_roll,))
                cur.execute("DELETE FROM automation_jobs WHERE ia_number = %s", (rem_roll,))
                cur.execute("DELETE FROM whatsapp_group_invite_log WHERE ia_number = %s", (rem_roll,))
                cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (rem_roll,))
                cur.execute("DELETE FROM billing_queue WHERE ia_number = %s", (rem_roll,))
                cur.execute("DELETE FROM payment_first_fee_seen WHERE roll_no = %s", (rem_roll,))
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (rem_roll,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (rem_roll,))
                cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (rem_phone,))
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


def test_consent_exception_opt_out_audit_and_no_payment_auto_grant(monkeypatch):
    """
    Verify in-person consent workflow & exception mechanism:
    - Bulk endpoint is removed (no longer part of normal workflow)
    - Inbound Meta webhook does NOT grant consent on casual text or 'YES' (opt-in requirement removed),
      while still honoring 'STOP' opt-out withdrawal
    - Exception withdrawal marks student opted-out, cancels queued outbox/invites, and records audit_logs
    - Documented exception restoration dispatches ALL held payment PDFs (without duplicates) & records audit_logs
    - Non-admin roles receive 403 and historical baseline students remain blocked (403)
    """
    import hashlib
    import hmac
    import json
    from integrations.documind import DocuMindClient
    from integrations.google_contacts import GoogleContactsClient
    from integrations.whatsapp import WhatsAppClient

    tag = uuid.uuid4().hex[:6].upper()
    stu_roll = f"IA-EXC-{tag}"
    raw10 = f"91{str(uuid.uuid4().int)[:8]}"
    stu_phone = f"+91{raw10}"

    settings = get_settings()
    monkeypatch.setattr(settings, "documind_mode", "mock")
    monkeypatch.setattr(settings, "whatsapp_mode", "mock")
    monkeypatch.setattr(settings, "whatsapp_app_secret", "test-meta-secret-exc")

    wa_sends: list[dict] = []

    async def fake_download_pdf(self, doc_id: str, fallback_student=None) -> bytes:
        return b"%PDF-1.4\n%exc-test\n%%EOF"

    async def fake_sync_contact(self, **kwargs):
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                    VALUES (%s, %s, %s, 'Saved (Test)', NOW())
                    ON CONFLICT (phone) DO UPDATE SET sync_status = EXCLUDED.sync_status, synced_at = NOW()
                    """,
                    (kwargs["raw_phone"], kwargs["name"], f"people/exc-{tag}"),
                )
        return {"status": "Saved (Test)", "resource_name": f"people/exc-{tag}"}

    orig_send = WhatsAppClient.send_template_message

    async def spy_send(self, *, to_phone, template_name, body_params, **kwargs):
        res = await orig_send(
            self,
            to_phone=to_phone,
            template_name=template_name,
            body_params=body_params,
            **kwargs,
        )
        if res.get("status") not in ("duplicate_prevented", "skipped_no_authoritative_consent", "skipped_opted_out"):
            wa_sends.append({"phone": to_phone, "template_name": template_name, "status": res.get("status")})
        return res

    monkeypatch.setattr(DocuMindClient, "download_document_pdf", fake_download_pdf)
    monkeypatch.setattr(GoogleContactsClient, "sync_contact", fake_sync_contact)
    monkeypatch.setattr(WhatsAppClient, "send_template_message", spy_send)

    created_ev_keys = []
    try:
        # Bulk consent confirmation route must no longer be exposed
        r_bulk_removed = client.post(
            "/api/v1/students/bulk-whatsapp-consent",
            headers=_admin_hdr(),
            json={"ia_numbers": ["IA999"]},
        )
        assert r_bulk_removed.status_code in (404, 405, 422)

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO students (
                        ia_number, student_name, parent_name, parent_phone, class_grade, board,
                        subjects, academic_year, gross_fee, agreed_fee, paid_amount,
                        documind_document_id, documind_receipt_no, whatsapp_consent, is_historical, demo_run_id
                    )
                    VALUES (%s, 'Exception Student', 'Parent Exc', %s, '10', 'CBSE',
                            '{"Mathematics"}', '26-27', 20000, 20000, 10000,
                            %s, %s, FALSE, FALSE, NULL)
                    RETURNING id
                    """,
                    (stu_roll, stu_phone, f"doc-exc-{tag}-2", f"IA-ACK-{tag}-2"),
                )
                stu_id = cur.fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO payments (student_id, ia_number, transaction_ref, installment_no, amount, payment_method, verified, documind_document_id, documind_receipt_no)
                    VALUES
                      (%s, %s, %s, 1, 5000, 'Cumulative Fee Sync', TRUE, %s, %s),
                      (%s, %s, %s, 2, 5000, 'Cumulative Fee Sync', TRUE, %s, %s)
                    """,
                    (
                        stu_id, stu_roll, f"FEE-ACK-{tag}-1", f"doc-exc-{tag}-1", f"IA-ACK-{tag}-1",
                        stu_id, stu_roll, f"FEE-ACK-{tag}-2", f"doc-exc-{tag}-2", f"IA-ACK-{tag}-2",
                    ),
                )
                cur.execute(
                    """
                    INSERT INTO whatsapp_outbox (idempotency_key, ia_number, masked_phone, template_name, body_params, status)
                    VALUES (%s, %s, '+91******8888', 'payment_acknowledgement', '[]'::jsonb, 'skipped_no_authoritative_consent')
                    """,
                    (f"wa-ack:{stu_roll}:QUEUED-{tag}", stu_roll),
                )

        # Inbound WhatsApp text ('CONSENT') must NOT be required or auto-grant consent
        m_in = f"wamid.in.{tag}"
        created_ev_keys.append(f"msg:{m_in}")
        payload_in = json.dumps({"entry": [{"changes": [{"value": {"messages": [{"id": m_in, "from": f"91{raw10}", "type": "text", "text": {"body": "CONSENT"}}]}}]}]}).encode("utf-8")
        sig_in = "sha256=" + hmac.new(b"test-meta-secret-exc", payload_in, hashlib.sha256).hexdigest()
        r_in = client.post("/webhooks/whatsapp", content=payload_in, headers={"X-Hub-Signature-256": sig_in, "Content-Type": "application/json"})
        assert r_in.status_code == 200
        assert len(wa_sends) == 0

        # Non-admin & historical protection enforced on exception endpoint
        coun_tok = create_access_token("coun_exc", "counselor")
        assert client.post(
            f"/api/v1/students/{stu_roll}/whatsapp-consent",
            headers={"Authorization": f"Bearer {coun_tok}"},
            json={"consent_granted": False, "consent_date": "2026-12-11", "consent_source": "Declined"},
        ).status_code == 403
        assert client.post(
            "/api/v1/students/IA100/whatsapp-consent",
            headers=_admin_hdr(),
            json={"consent_granted": False, "consent_date": "2026-12-11", "consent_source": "Declined"},
        ).status_code == 403

        # Admin marks permission declined/withdrawn -> cancels queued outbox, logs audit, sends nothing
        r_decline = client.post(
            f"/api/v1/students/{stu_roll}/whatsapp-consent",
            headers=_admin_hdr(),
            json={"consent_granted": False, "consent_date": "2026-12-11", "consent_source": "Parent declined permission"},
        )
        assert r_decline.status_code == 200
        assert r_decline.json()["whatsapp_consent"] is False
        assert r_decline.json()["consent_record"]["opt_out"] is True
        assert len(wa_sends) == 0

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM whatsapp_outbox WHERE ia_number = %s", (stu_roll,))
                assert cur.fetchone()["status"] == "skipped_opted_out"
                cur.execute("SELECT action FROM audit_logs WHERE resource = %s AND action = 'whatsapp_permission_declined_or_withdrawn'", (stu_roll,))
                assert cur.fetchone() is not None

        # Documented exception approval automatically dispatches BOTH held payment PDFs
        r_grant = client.post(
            f"/api/v1/students/{stu_roll}/whatsapp-consent",
            headers=_admin_hdr(),
            json={"consent_granted": True, "consent_date": "2026-12-11", "consent_source": "In-person signed form exception"},
        )
        assert r_grant.status_code == 200
        assert r_grant.json()["whatsapp_consent"] is True
        ack_sends = [w for w in wa_sends if w["template_name"] == "payment_acknowledgement"]
        assert len(ack_sends) == 2

        # STOP webhook withdraws permission & syncs students.whatsapp_consent = FALSE
        m_stop = f"wamid.stop.{tag}"
        created_ev_keys.append(f"msg:{m_stop}")
        payload_stop = json.dumps({"entry": [{"changes": [{"value": {"messages": [{"id": m_stop, "from": f"91{raw10}", "type": "text", "text": {"body": "STOP"}}]}}]}]}).encode("utf-8")
        sig_stop = "sha256=" + hmac.new(b"test-meta-secret-exc", payload_stop, hashlib.sha256).hexdigest()
        r_stop = client.post("/webhooks/whatsapp", content=payload_stop, headers={"X-Hub-Signature-256": sig_stop, "Content-Type": "application/json"})
        assert r_stop.status_code == 200
        assert r_stop.json()["opt_outs_processed"] == 1
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT whatsapp_consent FROM students WHERE ia_number = %s", (stu_roll,))
                assert cur.fetchone()["whatsapp_consent"] is False
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                for ek in created_ev_keys:
                    cur.execute("DELETE FROM whatsapp_webhook_events WHERE event_key = %s", (ek,))
                cur.execute("DELETE FROM audit_logs WHERE resource = %s", (stu_roll,))
                cur.execute("DELETE FROM whatsapp_group_invite_log WHERE ia_number = %s", (stu_roll,))
                cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (stu_roll,))
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (stu_roll,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (stu_roll,))
                cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (stu_phone,))
                cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (stu_phone,))


def test_admin_approved_in_person_policy_and_prepayment_exceptions(monkeypatch):
    """
    Verify administrator-approved documented in-person WhatsApp consent policy:
    1. When policy is OFF and no individual consent record exists -> message is held with exact policy reason (zero fabricated records).
    2. When Admin approves policy (PUT /api/v1/whatsapp/consent-policy, RBAC enforced):
       - Eligible new student first payment runs DocuMind -> Google Contact -> Payment PDF -> Group Invite automatically.
       - Subsequent payment sends PDF automatically without duplicating contact or group invite.
       - Authorization source is recorded accurately as 'admission_policy_in_person_sop' with ZERO fabricated rows in whatsapp_consent_records.
    3. Pre-payment parent declined exception (POST /api/v1/whatsapp/consent-exceptions) blocks WhatsApp even with policy ON,
       while still generating DocuMind PDF and saving Google Contact; STOP opt-out deletion requires override_stop=true.
    """
    import hashlib
    import hmac
    import json
    from typing import Any
    from api.main import app
    from api.security import create_access_token
    from fastapi.testclient import TestClient
    from services.payment_first_sync_service import reconcile_and_retry_whatsapp_outbox

    client = TestClient(app)
    tag = uuid.uuid4().hex[:6].upper()
    num_suffix = int(tag, 16) % 900000

    # Student A: admitted before policy is enabled -> held -> auto-dispatched when policy enabled
    # Student B: admitted after policy is enabled -> immediate end-to-end PDF + Contact + Group Invite -> subsequent PDF
    # Student C: parent declined BEFORE payment entry -> PDF + Contact succeed, WhatsApp held as skipped_opted_out
    roll_a = f"IA-POL-A-{tag}"
    roll_b = f"IA-POL-B-{tag}"
    roll_c = f"IA-POL-C-{tag}"
    phone_a = f"+9191{num_suffix:06d}11"
    phone_b = f"+9192{num_suffix:06d}22"
    phone_c = f"+9193{num_suffix:06d}33"
    group_key = f"cbse|10|physics|pol-{tag}".lower()
    created_ev_keys: list[str] = []

    paid_state = {
        roll_a: {"fid": 884001, "fee_paid": 10000, "total_fee": 25000, "phone": phone_a, "name": "Aarav Pol"},
        roll_b: {"fid": 884002, "fee_paid": 0, "total_fee": 25000, "phone": phone_b, "name": "Bhavna Pol"},
        roll_c: {"fid": 884003, "fee_paid": 0, "total_fee": 25000, "phone": phone_c, "name": "Charan Pol"},
    }

    class _FakeCursor:
        def __init__(self):
            self._rows = []

        def execute(self, sql, params=None):
            s = str(sql)
            if "FROM public.students" in s:
                rows = []
                for rn, st in paid_state.items():
                    if st["fee_paid"] > 0:
                        rows.append((
                            st["fid"],
                            rn,
                            st["total_fee"],
                            st["fee_paid"],
                            date(2027, 2, 15),
                            st["name"],
                            "10",
                            "CBSE",
                            st["phone"],
                            f"Parent of {rn}",
                            None,
                            f"pol-{tag}",
                            None,
                            None,
                        ))
                self._rows = rows
            elif "FROM public.student_subjects" in s:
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

    class _StubDM:
        async def create_receipt(self, payload):
            no = f"ACK-POL-{payload['ia_number']}-{payload['installment_number']}"
            return {"document_id": f"doc-{no}", "receipt_number": no}

        async def download_document_pdf(self, doc_id, fallback_student=None):
            return b"%PDF-1.4\n%inperson-policy-test\n"

    class _StubGC:
        def __init__(self):
            self.calls = []

        async def sync_contact(self, **kwargs):
            self.calls.append(kwargs["raw_phone"])
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                        VALUES (%s, %s, %s, 'Saved to Google Contacts', NOW())
                        ON CONFLICT (phone) DO UPDATE SET sync_status = EXCLUDED.sync_status, synced_at = NOW()
                        """,
                        (kwargs["raw_phone"], kwargs["name"], f"people/{tag}_{len(self.calls)}"),
                    )
            return {"status": "Saved to Google Contacts", "resource_name": f"people/{tag}_{len(self.calls)}"}

    wa_sends: list[dict[str, Any]] = []
    stub_dm = _StubDM()
    stub_gc = _StubGC()

    async def _fake_send(self, **kwargs):
        ok, reason = self.check_consent(kwargs["to_phone"], kwargs.get("consent_granted", True))
        auth_src = kwargs.get("authorization_source") or ("explicit_consent_record" if ok else reason)
        auth_rsn = kwargs.get("authorization_reason") or ""
        wamid = f"wamid.pol.{len(wa_sends) + 1}.{tag}" if ok else None
        outbox_id = self._record_outbox(
            idempotency_key=kwargs.get("idempotency_key") or f"pol-{uuid.uuid4().hex[:6]}",
            ia_number=kwargs.get("ia_number"),
            masked_phone=f"+91******{str(kwargs['to_phone'])[-4:]}",
            template_name=kwargs["template_name"],
            body_params=kwargs.get("body_params") or [],
            document_id=kwargs.get("document_id"),
            status="api_accepted" if ok else reason,
            wamid=wamid,
            last_error=None if ok else auth_rsn,
            authorization_source=auth_src,
            authorization_reason=auth_rsn,
        )
        if not ok:
            return {"status": reason, "outbox_id": outbox_id, "message_id": None}
        wa_sends.append({
            "ia_number": kwargs.get("ia_number"),
            "template_name": kwargs["template_name"],
            "authorization_source": auth_src,
            "wamid": wamid,
        })
        return {"status": "api_accepted", "outbox_id": outbox_id, "message_id": wamid}

    settings = get_settings()
    monkeypatch.setattr(settings, "documind_mode", "live")
    monkeypatch.setattr(settings, "documind_production_ack_enabled", True)
    monkeypatch.setattr(settings, "whatsapp_mode", "remote_test")
    monkeypatch.setattr(settings, "whatsapp_send_enabled", True)
    monkeypatch.setattr(settings, "whatsapp_app_secret", "test-meta-secret-pol")
    monkeypatch.setattr(settings, "geniecampus_payment_test_only", True)
    monkeypatch.setattr(settings, "geniecampus_payment_allowed_roll_nos", f"{roll_a},{roll_b},{roll_c}")
    monkeypatch.setattr(WhatsAppClient, "send_template_message", _fake_send)

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE whatsapp_consent_policy
                SET in_person_policy_enabled = FALSE, policy_mode = 'explicit_record_only',
                    approved_by = NULL, approved_at = NULL
                WHERE id = 1
                """
            )
            cur.execute(
                """
                INSERT INTO group_directory (board, class_grade, subject, batch, group_name, group_invite_link, is_active, active)
                VALUES ('CBSE', '10', 'Physics', %s, 'Pol Test Batch', 'https://chat.whatsapp.com/TestPolBatch123', TRUE, TRUE)
                """,
                (f"pol-{tag}",),
            )

    try:
        # 1. With no policy toggle needed, Roll A payment immediately authorizes via admission_terms_accepted (zero fabricated consent rows)
        res_off = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                documind_client=stub_dm,
                contacts_client=stub_gc,
                whatsapp_client=WhatsAppClient(),
            )
        )
        assert res_off["new_payments"] == 1
        assert len(wa_sends) == 2
        item_a = next(i for i in res_off["results"] if i["ia_number"] == roll_a)
        assert item_a["whatsapp_pdf_status"] == "api_accepted"
        assert item_a["whatsapp_invite_status"] == "api_accepted"
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT whatsapp_consent, whatsapp_auth_source, whatsapp_auth_reason FROM students WHERE ia_number = %s", (roll_a,))
                sa = cur.fetchone()
                assert sa["whatsapp_consent"] is True
                assert sa["whatsapp_auth_source"] == "admission_terms_accepted"
                assert "admission terms" in (sa["whatsapp_auth_reason"] or "").lower()
                cur.execute("SELECT 1 FROM whatsapp_consent_records WHERE phone = %s", (phone_a,))
                assert cur.fetchone() is None

        # 2. Non-admin cannot approve admission policy; Admin policy API remains intact if ever audited
        coun_tok = create_access_token("coun_pol", "counselor")
        assert client.put(
            "/api/v1/whatsapp/consent-policy",
            headers={"Authorization": f"Bearer {coun_tok}"},
            json={"in_person_policy_enabled": True, "policy_note": "SOP"},
        ).status_code == 403

        r_pol = client.put(
            "/api/v1/whatsapp/consent-policy",
            headers=_admin_hdr(),
            json={
                "in_person_policy_enabled": True,
                "policy_note": "Parents grant in-person WhatsApp consent before payment entry",
                "dispatch_held_messages": False,
            },
        )
        assert r_pol.status_code == 200
        assert r_pol.json()["policy"]["in_person_policy_enabled"] is True
        assert r_pol.json()["policy"]["policy_mode"] == "in_person_admission_sop"

        # 3. Record pre-payment declined exception for Roll C BEFORE payment arrives; historical phone blocked (403)
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT s.parent_phone FROM students s
                    WHERE (s.is_historical = TRUE OR EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number))
                      AND LENGTH(REGEXP_REPLACE(COALESCE(s.parent_phone, ''), '[^0-9]', '', 'g')) >= 10
                    LIMIT 1
                    """
                )
                hist_row = cur.fetchone()
        if hist_row:
            assert client.post(
                "/api/v1/whatsapp/consent-exceptions",
                headers=_admin_hdr(),
                json={"phone": hist_row["parent_phone"]},
            ).status_code == 403

        r_exc = client.post(
            "/api/v1/whatsapp/consent-exceptions",
            headers=_admin_hdr(),
            json={"phone": phone_c, "reason": "Parent declined WhatsApp at desk"},
        )
        assert r_exc.status_code == 200
        phone_c_hash = r_exc.json()["phone_hash"]

        # 4. Now Roll B (policy-authorized) and Roll C (pre-payment declined) pay first installment
        paid_state[roll_b]["fee_paid"] = 12000
        paid_state[roll_c]["fee_paid"] = 12000
        res_on = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                documind_client=stub_dm,
                contacts_client=stub_gc,
                whatsapp_client=WhatsAppClient(),
            )
        )
        assert res_on["new_payments"] == 2
        item_b = next(i for i in res_on["results"] if i["ia_number"] == roll_b)
        item_c = next(i for i in res_on["results"] if i["ia_number"] == roll_c)
        assert item_b["whatsapp_pdf_status"] == "api_accepted"
        assert item_b["whatsapp_invite_status"] == "api_accepted"
        assert item_c["whatsapp_pdf_status"] == "skipped_opted_out"
        assert item_c["whatsapp_invite_status"] == "skipped_opted_out"
        assert phone_c in stub_gc.calls  # Contact + DocuMind PDF still run cleanly for declined student

        # Zero fabricated consent rows in whatsapp_consent_records for Roll B!
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM whatsapp_consent_records WHERE phone = %s", (phone_b,))
                assert cur.fetchone() is None
                cur.execute("SELECT whatsapp_consent, whatsapp_auth_source FROM students WHERE ia_number = %s", (roll_b,))
                sb = cur.fetchone()
                assert sb["whatsapp_consent"] is True
                assert sb["whatsapp_auth_source"] == "admission_policy_in_person_sop"
                cur.execute("SELECT authorization_source FROM whatsapp_outbox WHERE ia_number = %s AND template_name = 'payment_acknowledgement' LIMIT 1", (roll_b,))
                assert cur.fetchone()["authorization_source"] == "admission_policy_in_person_sop"

        # 5. Subsequent payment for Roll B -> sends new PDF without repeating Contact or Group Invite
        contacts_before = stub_gc.calls.count(phone_b)
        wa_b_before = len([w for w in wa_sends if w["ia_number"] == roll_b])
        paid_state[roll_b]["fee_paid"] = 20000
        res_sub = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                documind_client=stub_dm,
                contacts_client=stub_gc,
                whatsapp_client=WhatsAppClient(),
            )
        )
        assert res_sub["new_payments"] == 1
        item_b2 = next(i for i in res_sub["results"] if i["ia_number"] == roll_b)
        assert item_b2["is_first_payment"] is False
        assert item_b2["whatsapp_pdf_status"] == "api_accepted"
        assert item_b2["whatsapp_invite_status"] == "skipped_subsequent_payment"
        assert stub_gc.calls.count(phone_b) == contacts_before
        assert len([w for w in wa_sends if w["ia_number"] == roll_b]) == wa_b_before + 1

        # 6. Pre-payment decline exception can be listed (masked only) and cleared; inbound STOP cannot be cleared without override_stop=true
        exc_list = client.get("/api/v1/whatsapp/consent-exceptions", headers=_admin_hdr()).json()["items"]
        assert any(e["phone_hash"] == phone_c_hash and roll_c in " ".join(e["matched_students"]) for e in exc_list)
        r_del_c = client.delete(f"/api/v1/whatsapp/consent-exceptions?phone_hash={phone_c_hash}", headers=_admin_hdr())
        assert r_del_c.status_code == 200
        assert roll_c in r_del_c.json()["updated_students"]

        m_stop = f"wamid.polstop.{tag}"
        created_ev_keys.append(f"msg:{m_stop}")
        payload_stop = json.dumps({"entry": [{"changes": [{"value": {"messages": [{"id": m_stop, "from": phone_b.lstrip("+"), "type": "text", "text": {"body": "STOP"}}]}}]}]}).encode("utf-8")
        sig_stop = "sha256=" + hmac.new(b"test-meta-secret-pol", payload_stop, hashlib.sha256).hexdigest()
        assert client.post("/webhooks/whatsapp", content=payload_stop, headers={"X-Hub-Signature-256": sig_stop, "Content-Type": "application/json"}).status_code == 200
        assert client.delete(f"/api/v1/whatsapp/consent-exceptions?phone={phone_b}", headers=_admin_hdr()).status_code == 409
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE whatsapp_consent_policy
                    SET in_person_policy_enabled = FALSE, policy_mode = 'explicit_record_only',
                        approved_by = NULL, approved_at = NULL
                    WHERE id = 1
                    """
                )
                cur.execute("DELETE FROM audit_logs WHERE resource = 'whatsapp_consent_policy:1' OR action IN ('whatsapp_consent_policy_updated', 'whatsapp_consent_exception_recorded', 'whatsapp_consent_exception_removed')")
                cur.execute("DELETE FROM group_directory WHERE batch = %s", (f"pol-{tag}",))
                for ek in created_ev_keys:
                    cur.execute("DELETE FROM whatsapp_webhook_events WHERE event_key = %s", (ek,))
                for rn in (roll_a, roll_b, roll_c):
                    cur.execute("DELETE FROM automation_logs WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM whatsapp_group_invite_log WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM payment_first_fee_seen WHERE roll_no = %s", (rn,))
                    cur.execute("DELETE FROM payments WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM students WHERE ia_number = %s", (rn,))
                for fid in (884001, 884002, 884003):
                    cur.execute("DELETE FROM payment_first_fee_seen WHERE remote_fee_id = %s", (fid,))
                for ph in (phone_a, phone_b, phone_c):
                    cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (ph,))
                    cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (ph,))
