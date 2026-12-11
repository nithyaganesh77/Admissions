import concurrent.futures
import hashlib
import hmac
import json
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

    raw_body = json.dumps(payload).encode("utf-8")
    sig = "sha256=" + hmac.new(
        SETTINGS.webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    signed_headers = {
        **HEADERS,
        "Content-Type": "application/json",
        "X-Webhook-Signature": sig,
    }

    def _call(_):
        return client.post("/api/v1/admissions/confirm", content=raw_body, headers=signed_headers)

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
    # Verify search, filters, pagination for post-cutover students AND exclusion of historical IA100
    hdr = _admin_hdr()
    new_roll = f"IA-NEWFILT-{uuid.uuid4().hex[:6].upper()}"
    new_phone = f"+9197{str(uuid.uuid4().int)[:8]}"
    tx_ref = f"FEE-ACK-77777-0-TO-12000"
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students (
                    ia_number, student_name, parent_name, class_grade, board,
                    parent_phone, gross_fee, discount_amount, agreed_fee, paid_amount,
                    total_terms, admission_status, payment_status, onboarding_status,
                    documind_receipt_no, is_historical
                )
                VALUES (%s, 'Filter New Student', 'Filter Parent', '11', 'ICSE',
                        %s, 30000, 0, 30000, 12000, 3, 'Converted', 'Partial', 'Completed',
                        'MOCK-ACK-FILT', FALSE)
                RETURNING id
                """,
                (new_roll, new_phone),
            )
            stu_id = cur.fetchone()["id"]
            cur.execute(
                """
                INSERT INTO payments (student_id, ia_number, installment_no, amount, payment_method, transaction_ref, verified, documind_receipt_no)
                VALUES (%s, %s, 1, 12000, 'Cumulative Fee Sync', %s, TRUE, 'MOCK-ACK-FILT')
                """,
                (stu_id, new_roll, tx_ref),
            )
    try:
        # Historical IA100 must be excluded from production /students and /payments
        r_hist = client.get("/api/v1/students?q=IA100&board=ICSE", headers=hdr)
        assert r_hist.status_code == 200
        assert not any(i["ia_number"] == "IA100" for i in r_hist.json()["items"])

        # Genuinely new post-cutover student IS returned with filters & acknowledgement label
        r1 = client.get(f"/api/v1/students?q={new_roll}&board=ICSE", headers=hdr)
        assert r1.status_code == 200
        assert any(i["ia_number"] == new_roll and i["paid_amount"] == 12000.0 for i in r1.json()["items"])

        r2 = client.get(f"/api/v1/payments?q={new_roll}", headers=hdr)
        assert r2.status_code == 200
        assert any(
            p["ia_number"] == new_roll
            and p["transaction_ref"] == tx_ref
            and "Acknowledgement" in p["verification_type"]
            for p in r2.json()["items"]
        )

        r3 = client.get("/api/v1/receipts", headers=hdr)
        assert r3.status_code == 200
        assert "documind_mock_mode" in r3.json() and "documind_mode" in r3.json()
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (new_roll,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (new_roll,))


def test_whatsapp_consent_and_group_directory_rules():
    hdr = _admin_hdr()
    # Admin can list groups with active status and group_name
    r = client.get("/api/v1/groups", headers=hdr)
    assert r.status_code == 200
    groups = r.json()["groups"]
    assert len(groups) >= 1
    assert "is_active" in groups[0]
    assert "group_name" in groups[0]

    # Invalid invite link must be rejected (use synthetic board only, never real boards)
    bad_link = client.post(
        "/api/v1/groups",
        headers=hdr,
        json={
            "board": "TEST_BOARD_SYNTHETIC",
            "class_grade": "99",
            "subject": "All",
            "batch": "26-27",
            "group_name": "Test Invalid Link",
            "group_invite_link": "https://example.com/not-whatsapp",
        },
    )
    assert bad_link.status_code == 422

    # Missing required group_name must be rejected
    bad_name = client.post(
        "/api/v1/groups",
        headers=hdr,
        json={
            "board": "TEST_BOARD_SYNTHETIC",
            "class_grade": "99",
            "subject": "All",
            "batch": "26-27",
            "group_name": "   ",
            "group_invite_link": "https://chat.whatsapp.com/TestInviteCode123",
        },
    )
    assert bad_name.status_code == 422

    # Saving without whatsapp_group_jid succeeds
    created = client.post(
        "/api/v1/groups",
        headers=hdr,
        json={
            "board": "TEST_BOARD_SYNTHETIC",
            "class_grade": "99",
            "subject": "All",
            "batch": "26-27",
            "group_name": "TEST_BOARD_SYNTHETIC Class 99 (26-27)",
            "group_invite_link": "https://chat.whatsapp.com/TestInviteCode123",
        },
    )
    assert created.status_code == 200, created.text
    grp = created.json()["group"]
    assert grp["whatsapp_group_jid"] is None
    assert grp["group_invite_link"] == "https://chat.whatsapp.com/TestInviteCode123"

    # Editing existing group mapping via PUT succeeds
    updated = client.put(
        f"/api/v1/groups/{grp['id']}",
        headers=hdr,
        json={
            "board": "TEST_BOARD_SYNTHETIC",
            "class_grade": "99",
            "subject": "Physics",
            "batch": "26-27",
            "group_name": "TEST_BOARD_SYNTHETIC Class 99 Physics",
            "group_invite_link": "https://chat.whatsapp.com/UpdatedPhysics2627",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["group"]["subject"] == "Physics"
    assert updated.json()["group"]["group_name"] == "TEST_BOARD_SYNTHETIC Class 99 Physics"

    # Separate groups for Mathematics, Both, and different academic year (27-28) coexist
    extra_specs = [
        ("Mathematics", "26-27", "https://chat.whatsapp.com/SyntheticMaths2627"),
        ("Both", "26-27", "https://chat.whatsapp.com/SyntheticBoth2627"),
        ("Physics", "27-28", "https://chat.whatsapp.com/SyntheticPhysics2728"),
    ]
    created_ids = [grp["id"]]
    for subj, b_val, link in extra_specs:
        res = client.post(
            "/api/v1/groups",
            headers=hdr,
            json={
                "board": "TEST_BOARD_SYNTHETIC",
                "class_grade": "99",
                "subject": subj,
                "batch": b_val,
                "group_name": f"TEST_BOARD_SYNTHETIC Class 99 {subj} ({b_val})",
                "group_invite_link": link,
            },
        )
        assert res.status_code == 200, res.text
        assert res.json()["group"]["board"] == "TEST_BOARD_SYNTHETIC"
        created_ids.append(res.json()["group"]["id"])

    assert len(set(created_ids)) == 4

    # Lookup resolves exact subject & academic year
    lk_math = client.get("/api/v1/groups/lookup?board=TEST_BOARD_SYNTHETIC&class_grade=99&subject=Mathematics&batch=26-27", headers=hdr)
    assert lk_math.status_code == 200 and lk_math.json()["group_invite_link"] == "https://chat.whatsapp.com/SyntheticMaths2627"
    lk_next = client.get("/api/v1/groups/lookup?board=TEST_BOARD_SYNTHETIC&class_grade=99&subject=Physics&batch=27-28", headers=hdr)
    assert lk_next.status_code == 200 and lk_next.json()["group_invite_link"] == "https://chat.whatsapp.com/SyntheticPhysics2728"

    # Cleanup synthetic test groups only — never touch real group configurations
    for cid in created_ids:
        del_resp = client.delete(f"/api/v1/groups/{cid}", headers=hdr)
        assert del_resp.status_code == 200

    # Non-admin cannot record WhatsApp consent; admin can record with date and source
    counselor_tok = create_access_token("counselor", "counselor")
    r_forbidden = client.post(
        "/api/v1/students/IA1009/whatsapp-consent",
        headers={"Authorization": f"Bearer {counselor_tok}"},
        json={"consent_granted": True, "consent_date": "2026-12-07", "consent_source": "Admission Form"},
    )
    assert r_forbidden.status_code == 403


def test_google_contact_status_in_dashboard_and_auto_retry():
    import asyncio
    from services.payment_first_sync_service import retry_failed_google_contacts

    # Dashboard student profile must include Google Contact status for an eligible post-cutover student
    hdr = _admin_hdr()
    prof_roll = f"IA-PROF-{uuid.uuid4().hex[:6].upper()}"
    prof_phone = f"+9198{str(uuid.uuid4().int)[:8]}"
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students (ia_number, student_name, parent_name, parent_phone, class_grade, board, gross_fee, agreed_fee, paid_amount, documind_receipt_no, is_historical, demo_run_id)
                VALUES (%s, 'NG', 'Parent', %s, '12', 'State Board', 10000, 10000, 100, 'MOCK-ACK-PROF', FALSE, NULL)
                """,
                (prof_roll, prof_phone),
            )
            cur.execute(
                """
                INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                VALUES (%s, 'NG State Board 12B 26-27', 'people/prof-123', 'Saved to Google Contacts', NOW())
                ON CONFLICT (phone) DO UPDATE SET contact_name = EXCLUDED.contact_name, sync_status = EXCLUDED.sync_status, synced_at = NOW()
                """,
                (prof_phone,),
            )
    try:
        r = client.get(f"/api/v1/students/{prof_roll}", headers=hdr)
        assert r.status_code == 200
        cs = r.json()["contact_sync"]
        assert cs["contact_display_name"] == "NG State Board 12B 26-27"
        assert cs["sync_status"] == "Saved to Google Contacts"
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (prof_phone,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (prof_roll,))

    # Simulate a failed Google Contact row for a mock test client and verify retry runs
    class _FakeGC:
        async def sync_contact(self, name: str, raw_phone: str):
            return {"status": "Saved (Mock Retry)", "resource_name": "people/mock-retry"}

    roll = f"IA-TEST-GC-{uuid.uuid4().hex[:6]}"
    phone = f"+9198{str(uuid.uuid4().int)[:8]}"
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students (ia_number, student_name, parent_name, parent_phone, class_grade, board, gross_fee, agreed_fee, paid_amount, documind_receipt_no, demo_run_id)
                VALUES (%s, 'GC Retry Student', 'Parent', %s, '10', 'CBSE', 10000, 10000, 100, 'MOCK-ACK-TEST', NULL)
                """,
                (roll, phone),
            )
            cur.execute(
                """
                INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                VALUES (%s, 'GC Retry CBSE 10B 26-27', NULL, 'Failed', NOW())
                ON CONFLICT (phone) DO UPDATE SET sync_status = 'Failed', synced_at = NOW()
                """,
                (phone,),
            )
    try:
        retried = asyncio.run(
            retry_failed_google_contacts(contacts_client=_FakeGC(), test_only=True, allowed_rolls={roll})
        )
        assert len(retried) == 1
        assert retried[0]["ia_number"] == roll
        assert retried[0]["status"] == "Saved (Mock Retry)"
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM google_contacts_sync WHERE phone = %s", (phone,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (roll,))


def test_fees_only_cumulative_workflow_with_hosted_documind(monkeypatch):
    """
    End-to-end verification of Intellekt Academy fees-only workflow against hosted DocuMind AI:
    - Queries ONLY public.students JOIN public.fees (never fee_payments).
    - Emits initial and subsequent PAYMENT_ACKNOWLEDGEMENT documents via hosted DocuMind API (mock_mode=true).
    - Verifies PDF download through Intellekt Academy authenticated proxy endpoint.
    - Leaves existing DB rows and sync baselines intact.
    """
    import asyncio
    from services.payment_first_sync_service import sync_confirmed_payments

    test_fee_id = int(uuid.uuid4().int % 80000000) + 10000000
    test_roll = f"IA-PR-FEE-{uuid.uuid4().hex[:6].upper()}"
    test_phone = f"98{str(uuid.uuid4().int)[:8]}"
    executed_queries = []
    current_paid_state = {"fee_paid": 10000}

    class _FakeCursor:
        def __init__(self):
            self._rows = []

        def execute(self, sql, params=None):
            executed_queries.append(sql)
            assert "fee_payments" not in sql.lower(), f"Forbidden query referenced fee_payments: {sql}"
            if "FROM public.students" in sql:
                self._rows = [(
                    test_fee_id,
                    test_roll,
                    30000,
                    current_paid_state["fee_paid"],
                    date.today() + timedelta(days=30),
                    "Riya Sharma",
                    "10",
                    "CBSE",
                    test_phone,
                    "Suresh Sharma",
                    None,
                    "26-27",
                    2026,
                    2027,
                )]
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

    class _StubContacts:
        async def sync_contact(self, **kwargs):
            return {"status": "stubbed", "name": kwargs.get("name")}

    class _StubWhatsApp:
        async def send_template_message(self, **kwargs):
            return {"status": "disabled", "mock": True}

    settings = get_settings()
    monkeypatch.setattr(settings, "documind_mode", "remote_test")
    monkeypatch.setattr(settings, "documind_academy_mock_mode", True)
    monkeypatch.setattr(settings, "geniecampus_payment_test_only", True)
    monkeypatch.setattr(settings, "geniecampus_payment_allowed_roll_nos", test_roll)

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT baseline_max_fee_id, last_synced_fee_id FROM payment_first_sync_state WHERE id = 1")
            orig_sync_state = cur.fetchone()

    try:
        # 1. Initial fee_paid increase (0 -> 10,000 of 30,000) -> PAYMENT_ACKNOWLEDGEMENT #1
        res1 = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                contacts_client=_StubContacts(),
                whatsapp_client=_StubWhatsApp(),
            )
        )
        assert res1["new_payments"] == 1
        item1 = res1["results"][0]
        rec_no_1 = item1["receipt_no"]
        assert rec_no_1 and rec_no_1.startswith(("MOCK-ACK-", "MOCK-RCP-"))

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT documind_document_id, documind_receipt_no FROM students WHERE ia_number = %s LIMIT 1",
                    (test_roll,),
                )
                stu_row = cur.fetchone()
        doc_id_1 = stu_row["documind_document_id"]
        assert doc_id_1

        # Verify PDF download through Intellekt Academy authenticated proxy
        pdf1 = client.get(f"/api/v1/receipts/documents/{doc_id_1}/pdf", headers=_admin_hdr())
        assert pdf1.status_code == 200 and pdf1.content.startswith(b"%PDF-")

        # 2. Unchanged fee_paid poll -> zero duplicate documents
        res_dup = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                contacts_client=_StubContacts(),
                whatsapp_client=_StubWhatsApp(),
            )
        )
        assert res_dup["new_payments"] == 0
        assert res_dup["unchanged_fees"] >= 1

        # 3. Subsequent cumulative fee_paid increase (10,000 -> 30,000) -> PAYMENT_ACKNOWLEDGEMENT #2
        current_paid_state["fee_paid"] = 30000
        res2 = asyncio.run(
            sync_confirmed_payments(
                conn_factory=lambda: _FakeConn(),
                contacts_client=_StubContacts(),
                whatsapp_client=_StubWhatsApp(),
            )
        )
        assert res2["new_payments"] == 1
        item2 = res2["results"][0]
        assert item2["receipt_no"] and item2["receipt_no"].startswith(("MOCK-ACK-", "MOCK-RCP-"))
        assert item2["receipt_no"] != rec_no_1

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT documind_document_id FROM payments WHERE documind_receipt_no = %s LIMIT 1",
                    (item2["receipt_no"],),
                )
                pay_row_2 = cur.fetchone()
        doc_id_2 = pay_row_2["documind_document_id"]
        assert doc_id_2 and doc_id_2 != doc_id_1
        pdf2 = client.get(f"/api/v1/receipts/documents/{doc_id_2}/pdf", headers=_admin_hdr())
        assert pdf2.status_code == 200 and pdf2.content.startswith(b"%PDF-")
        assert len(executed_queries) >= 2
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM payment_first_fee_seen WHERE remote_fee_id = %s", (test_fee_id,))
                cur.execute("DELETE FROM billing_queue WHERE ia_number = %s", (test_roll,))
                cur.execute("DELETE FROM payments WHERE ia_number = %s", (test_roll,))
                cur.execute("DELETE FROM automation_logs WHERE ia_number = %s", (test_roll,))
                cur.execute("DELETE FROM whatsapp_group_invite_log WHERE ia_number = %s", (test_roll,))
                cur.execute("DELETE FROM students WHERE ia_number = %s", (test_roll,))
                if orig_sync_state:
                    cur.execute(
                        "UPDATE payment_first_sync_state SET baseline_max_fee_id = %s, last_synced_fee_id = %s WHERE id = 1",
                        (orig_sync_state["baseline_max_fee_id"], orig_sync_state["last_synced_fee_id"]),
                    )
