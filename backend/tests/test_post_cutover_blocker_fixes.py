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
            wa_sends.append(dict(kwargs))
            return await super().send_template_message(**kwargs)

    settings = get_settings()
    monkeypatch.setattr(settings, "documind_mode", "mock")
    monkeypatch.setattr(settings, "whatsapp_mode", "mock")
    monkeypatch.setattr(settings, "geniecampus_payment_test_only", True)
    monkeypatch.setattr(settings, "geniecampus_payment_allowed_roll_nos", syn_roll)

    try:
        # 1. First payment arrives WITHOUT consent and WITH next_due = NULL (Blocker 1, 2, 5, 6)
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
        # WhatsApp blocked because verified consent not recorded yet
        assert item1["whatsapp_pdf_status"] == "skipped_no_authoritative_consent"
        assert item1["whatsapp_invite_status"] == "skipped_no_authoritative_consent"

        # Check DocuMind payload: no payment_date, observed IST detection timestamp, unclipped verification_status
        assert "payment_date" not in dm_payloads[0]
        assert dm_payloads[0]["payment_detection_timestamp"].endswith("IST")
        assert len(dm_payloads[0]["verification_status"]) <= 30

        # Check Blocker 6: partial payment with NULL next_due sends 'To Be Scheduled', NOT 'Fully Paid'
        ack_attempt = next(s for s in wa_sends if s["template_name"] == "payment_acknowledgement")
        assert ack_attempt["body_params"][6] == "To Be Scheduled"

        # 2. Admin records verified consent -> automatically dispatches pending PDF + one-time group invite!
        wa_sends.clear()
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO whatsapp_consent_records (phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at)
                    VALUES (%s, TRUE, FALSE, 'staff_verified_form', NOW(), NOW())
                    ON CONFLICT (phone) DO UPDATE SET consent_granted = TRUE, opt_out = FALSE, updated_at = NOW()
                    """,
                    (syn_phone,),
                )
                cur.execute("UPDATE students SET whatsapp_consent = TRUE WHERE ia_number = %s", (syn_roll,))
        disp = asyncio.run(
            dispatch_pending_whatsapp_after_consent(
                syn_roll,
                documind_client=_SpyDM(),
                contacts_client=_SpyGC(),
                whatsapp_client=_SpyWA(),
            )
        )
        assert disp["status"] == "dispatched"
        assert disp["whatsapp_pdf_status"] == "sent"
        assert disp["whatsapp_invite_status"] == "sent"
        assert len(gc_calls) == 1  # Contact not recreated!
        grp_send = next(s for s in wa_sends if s["template_name"] == "class_group_invitation")
        assert grp_send["body_params"][4] == grp_link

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


def test_bulk_whatsapp_consent_opt_out_and_pending_pdf_dispatch(monkeypatch):
    """
    Verify simplified WhatsApp consent workflow:
    - Payment alone never grants consent
    - Bulk confirmation updates eligible students & sends ALL held payment PDFs
    - Opted-out parents and historical students are preserved/blocked
    - Duplicate bulk calls do not resend PDFs
    - Pre-recorded phone consent syncs automatically on first payment & when recorded after payment
    """
    from unittest.mock import AsyncMock

    from integrations.documind import DocuMindClient
    from integrations.google_contacts import GoogleContactsClient
    from integrations.whatsapp import WhatsAppClient

    tag = uuid.uuid4().hex[:6].upper()
    s1_roll = f"IA-BULK1-{tag}"
    s2_roll = f"IA-BULK2-{tag}"
    opt_roll = f"IA-BULKO-{tag}"
    pre_roll = f"IA-BULKP-{tag}"
    s1_phone = f"+9195{str(uuid.uuid4().int)[:8]}"
    s2_phone = f"+9194{str(uuid.uuid4().int)[:8]}"
    opt_phone = f"+9193{str(uuid.uuid4().int)[:8]}"
    pre_phone = f"+9192{str(uuid.uuid4().int)[:8]}"

    wa_sends: list[dict] = []

    async def fake_download_pdf(self, doc_id: str, fallback_student=None) -> bytes:
        return b"%PDF-1.4\n%bulk-test\n%%EOF"

    async def fake_sync_contact(self, **kwargs):
        ph = kwargs["raw_phone"]
        cname = kwargs.get("name") or f"{kwargs.get('student_name', 'Student')} CBSE 10B 26-27"
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                    VALUES (%s, %s, %s, 'Saved (Test)', NOW())
                    ON CONFLICT (phone) DO UPDATE SET contact_name = EXCLUDED.contact_name, sync_status = EXCLUDED.sync_status, synced_at = NOW()
                    """,
                    (ph, cname, f"people/bulk-{tag}"),
                )
        return {"status": "Saved (Test)", "resource_name": f"people/bulk-{tag}"}

    orig_send_template = WhatsAppClient.send_template_message

    async def spy_send_template(self, *, to_phone, template_name, body_params, **kwargs):
        res = await orig_send_template(
            self,
            to_phone=to_phone,
            template_name=template_name,
            body_params=body_params,
            **kwargs,
        )
        if res.get("status") not in ("duplicate_prevented", "skipped_no_authoritative_consent", "skipped_opted_out"):
            wa_sends.append(
                {
                    "phone": to_phone,
                    "template_name": template_name,
                    "idempotency_key": kwargs.get("idempotency_key"),
                    "status": res.get("status"),
                }
            )
        return res

    settings = get_settings()
    monkeypatch.setattr(settings, "documind_mode", "mock")
    monkeypatch.setattr(settings, "whatsapp_mode", "mock")
    monkeypatch.setattr(DocuMindClient, "download_document_pdf", fake_download_pdf)
    monkeypatch.setattr(GoogleContactsClient, "sync_contact", fake_sync_contact)
    monkeypatch.setattr(WhatsAppClient, "send_template_message", spy_send_template)

    try:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                # 1) Eligible student with 2 held payments and NO consent yet
                cur.execute(
                    """
                    INSERT INTO students (
                        ia_number, student_name, parent_name, parent_phone, class_grade, board,
                        subjects, academic_year, gross_fee, agreed_fee, paid_amount,
                        documind_document_id, documind_receipt_no, whatsapp_consent, is_historical, demo_run_id
                    )
                    VALUES (%s, 'Bulk One', 'Parent One', %s, '10', 'CBSE',
                            '{"Mathematics","Physics"}', '26-27', 24000, 24000, 12000,
                            %s, %s, FALSE, FALSE, NULL)
                    RETURNING id
                    """,
                    (s1_roll, s1_phone, f"doc-{tag}-2", f"IA-ACK-{tag}-2"),
                )
                s1_id = cur.fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO payments (student_id, ia_number, transaction_ref, installment_no, amount, payment_method, verified, documind_document_id, documind_receipt_no)
                    VALUES
                      (%s, %s, %s, 1, 6000, 'Cumulative Fee Sync', TRUE, %s, %s),
                      (%s, %s, %s, 2, 6000, 'Cumulative Fee Sync', TRUE, %s, %s)
                    """,
                    (
                        s1_id, s1_roll, f"FEE-ACK-{tag}-1", f"doc-{tag}-1", f"IA-ACK-{tag}-1",
                        s1_id, s1_roll, f"FEE-ACK-{tag}-2", f"doc-{tag}-2", f"IA-ACK-{tag}-2",
                    ),
                )

                # 2) Eligible student with 1 held payment and NO consent yet
                cur.execute(
                    """
                    INSERT INTO students (
                        ia_number, student_name, parent_name, parent_phone, class_grade, board,
                        subjects, academic_year, gross_fee, agreed_fee, paid_amount,
                        documind_document_id, documind_receipt_no, whatsapp_consent, is_historical, demo_run_id
                    )
                    VALUES (%s, 'Bulk Two', 'Parent Two', %s, '10', 'CBSE',
                            '{"Physics"}', '26-27', 20000, 20000, 5000,
                            %s, %s, FALSE, FALSE, NULL)
                    RETURNING id
                    """,
                    (s2_roll, s2_phone, f"doc-{tag}-3", f"IA-ACK-{tag}-3"),
                )
                s2_id = cur.fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO payments (student_id, ia_number, transaction_ref, installment_no, amount, payment_method, verified, documind_document_id, documind_receipt_no)
                    VALUES (%s, %s, %s, 1, 5000, 'Cumulative Fee Sync', TRUE, %s, %s)
                    """,
                    (s2_id, s2_roll, f"FEE-ACK-{tag}-3", f"doc-{tag}-3", f"IA-ACK-{tag}-3"),
                )

                # 3) Eligible student whose parent previously OPTED OUT
                cur.execute(
                    """
                    INSERT INTO students (
                        ia_number, student_name, parent_name, parent_phone, class_grade, board,
                        subjects, academic_year, gross_fee, agreed_fee, paid_amount,
                        documind_document_id, documind_receipt_no, whatsapp_consent, is_historical, demo_run_id
                    )
                    VALUES (%s, 'Opted Out Student', 'Opt Parent', %s, '10', 'CBSE',
                            '{"Mathematics"}', '26-27', 20000, 20000, 5000,
                            %s, %s, FALSE, FALSE, NULL)
                    RETURNING id
                    """,
                    (opt_roll, opt_phone, f"doc-{tag}-opt", f"IA-ACK-{tag}-OPT"),
                )
                opt_id = cur.fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO payments (student_id, ia_number, transaction_ref, installment_no, amount, payment_method, verified, documind_document_id, documind_receipt_no)
                    VALUES (%s, %s, %s, 1, 5000, 'Cumulative Fee Sync', TRUE, %s, %s)
                    """,
                    (opt_id, opt_roll, f"FEE-ACK-{tag}-OPT", f"doc-{tag}-opt", f"IA-ACK-{tag}-OPT"),
                )
                cur.execute(
                    """
                    INSERT INTO whatsapp_consent_records (phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at)
                    VALUES (%s, FALSE, TRUE, 'whatsapp_inbound_stop', NOW(), NOW())
                    ON CONFLICT (phone) DO UPDATE SET consent_granted = FALSE, opt_out = TRUE, updated_at = NOW()
                    """,
                    (opt_phone,),
                )

        # Dashboard & students list show pending_consent_count and filter pending cleanly
        r_list = client.get("/api/v1/students?consent_status=pending&include_test=true", headers=_admin_hdr())
        assert r_list.status_code == 200
        list_body = r_list.json()
        assert list_body["pending_consent_count"] >= 2
        listed_ias = {x["ia_number"] for x in list_body["items"]}
        assert s1_roll in listed_ias and s2_roll in listed_ias
        assert opt_roll not in listed_ias  # Opted out students are not shown as pending consent

        r_ov = client.get("/api/v1/dashboard/overview", headers=_admin_hdr())
        assert r_ov.status_code == 200
        assert r_ov.json()["metrics"]["pending_consent_count"] >= 2

        # Accountant must receive 403 on bulk consent
        acc_tok = create_access_token("acct", "accountant")
        assert (
            client.post(
                "/api/v1/students/bulk-whatsapp-consent",
                headers={"Authorization": f"Bearer {acc_tok}"},
                json={"ia_numbers": [s1_roll], "consent_source": "Written Admission Form"},
            ).status_code
            == 403
        )

        # Execute bulk confirmation across eligible, opted-out, and historical students
        r_bulk = client.post(
            "/api/v1/students/bulk-whatsapp-consent",
            headers=_admin_hdr(),
            json={
                "ia_numbers": [s1_roll, s2_roll, opt_roll, "IA100"],
                "consent_granted": True,
                "consent_date": "2026-12-11",
                "consent_source": "Written Admission Form",
            },
        )
        assert r_bulk.status_code == 200
        bulk_data = r_bulk.json()
        assert bulk_data["confirmed"] == 2
        assert bulk_data["dispatched"] == 2
        assert bulk_data["skipped_opted_out"] == 1
        assert bulk_data["blocked_historical"] == 1

        # Verify ALL 3 held PDFs (2 installments for s1, 1 installment for s2) were dispatched,
        # plus at most one group invite per student, and 0 for opt_roll/IA100
        ack_sends = [w for w in wa_sends if w["template_name"] == "payment_acknowledgement"]
        grp_sends = [w for w in wa_sends if w["template_name"] == "class_group_invitation"]
        assert len(ack_sends) == 3
        assert len(grp_sends) <= 2
        assert {w["phone"] for w in wa_sends} == {s1_phone, s2_phone}
        assert opt_phone not in {w["phone"] for w in wa_sends}

        total_before_dup = len(wa_sends)
        # Re-running bulk confirmation must remain strictly idempotent (zero duplicate PDFs or invites)
        r_bulk_dup = client.post(
            "/api/v1/students/bulk-whatsapp-consent",
            headers=_admin_hdr(),
            json={"ia_numbers": [s1_roll, s2_roll], "consent_source": "Written Admission Form"},
        )
        assert r_bulk_dup.status_code == 200
        assert len(wa_sends) == total_before_dup

        # Opt-out must remain TRUE in DB
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT consent_granted, opt_out FROM whatsapp_consent_records WHERE phone = %s", (opt_phone,))
                opt_rec = cur.fetchone()
                assert opt_rec["opt_out"] is True and opt_rec["consent_granted"] is False

        # Pre-recording consent by phone after payment also syncs & dispatches
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO students (
                        ia_number, student_name, parent_name, parent_phone, class_grade, board,
                        subjects, academic_year, gross_fee, agreed_fee, paid_amount,
                        documind_document_id, documind_receipt_no, whatsapp_consent, is_historical, demo_run_id
                    )
                    VALUES (%s, 'Pre Phone Stu', 'Pre Parent', %s, '10', 'CBSE',
                            '{"Mathematics"}', '26-27', 18000, 18000, 4000,
                            %s, %s, FALSE, FALSE, NULL)
                    RETURNING id
                    """,
                    (pre_roll, pre_phone, f"doc-{tag}-pre", f"IA-ACK-{tag}-PRE"),
                )
                pre_id = cur.fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO payments (student_id, ia_number, transaction_ref, installment_no, amount, payment_method, verified, documind_document_id, documind_receipt_no)
                    VALUES (%s, %s, %s, 1, 4000, 'Cumulative Fee Sync', TRUE, %s, %s)
                    """,
                    (pre_id, pre_roll, f"FEE-ACK-{tag}-PRE", f"doc-{tag}-pre", f"IA-ACK-{tag}-PRE"),
                )

        r_phone = client.post(
            "/api/v1/whatsapp-consent",
            headers=_admin_hdr(),
            json={"phone": pre_phone, "consent_granted": True, "consent_source": "Admission Desk"},
        )
        assert r_phone.status_code == 200
        assert pre_roll in r_phone.json()["synced_students"]
        ack_after_phone = [w for w in wa_sends if w["template_name"] == "payment_acknowledgement"]
        assert len(ack_after_phone) == 4
        assert ack_after_phone[-1]["phone"] == pre_phone
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                for rn in (s1_roll, s2_roll, opt_roll, pre_roll):
                    cur.execute("DELETE FROM whatsapp_group_invite_log WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM payments WHERE ia_number = %s", (rn,))
                    cur.execute("DELETE FROM students WHERE ia_number = %s", (rn,))
                for ph in (s1_phone, s2_phone, opt_phone, pre_phone):
                    cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (ph,))
                    cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (ph,))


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

        # Overview & Payments expose both the valid student and the overpaid manual verification alert + no-store headers
        r_ov = client.get("/api/v1/dashboard/overview", headers=_admin_hdr())
        assert r_ov.status_code == 200
        assert "no-store" in r_ov.headers.get("cache-control", "").lower()
        assert any(v["roll_no"] == bad_roll for v in r_ov.json()["pending_verifications"])

        r_pay = client.get("/api/v1/payments", headers=_admin_hdr())
        assert r_pay.status_code == 200
        assert "no-store" in r_pay.headers.get("cache-control", "").lower()
        assert any(d["ia_number"] == bad_roll for d in r_pay.json()["detected_increases"])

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
