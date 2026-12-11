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
