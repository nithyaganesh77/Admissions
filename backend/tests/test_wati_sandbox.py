"""
Isolated integration tests for WATI API v3 & Sandbox integration:
- Preserves existing Meta WhatsApp Cloud API integration & endpoints.
- Verifies WATI API v3 endpoints (/api/ext/v3/...) and Bearer auth.
- Verifies WATI webhook auth mechanisms (HMAC-SHA256 headers, Bearer/custom headers, query token).
- Verifies incoming messages (text + STOP opt-out + BSUID), delivered, read, and failure events.
- Verifies monotonic outbox state transitions and persistent PostgreSQL deduplication (wati_webhook_events).
- Verifies PII masking, WHATSAPP_SEND_ENABLED=false gate, authorized test number restriction,
  and historical student protection.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import sys
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from api.config import get_settings  # noqa: E402
from api.db import get_db_conn  # noqa: E402
from api.main import app  # noqa: E402
from api.security import create_access_token, mask_pii_payload  # noqa: E402
from integrations.wati import WatiClient, normalize_wati_base_url  # noqa: E402
from services.wati_webhook_service import ensure_wati_schema, is_wati_sample_callback  # noqa: E402

client = TestClient(app)


def _admin_hdr() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token('admin', 'admin')}"}


def _hmac_sig(secret: str, raw_bytes: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), raw_bytes, hashlib.sha256).hexdigest()


def test_wati_base_url_normalization_and_pii_masking():
    assert normalize_wati_base_url("https://live-mt-server.wati.io/") == "https://live-mt-server.wati.io"
    assert normalize_wati_base_url("https://live-mt-server.wati.io/api/ext/v3") == "https://live-mt-server.wati.io"
    with pytest.raises(ValueError):
        normalize_wati_base_url("http://live-mt-server.wati.io")

    masked = mask_pii_payload(
        {
            "waId": "919800006555",
            "channelPhoneNumber": "+919876543210",
            "operatorEmail": "counselor@intellekt.in",
            "api_key": "secret-wati-token",
            "Authorization": "Bearer super-secret",
        }
    )
    assert masked["waId"] == "+91******6555"
    assert masked["channelPhoneNumber"] == "+91******3210"
    assert masked["operatorEmail"] == "co***@intellekt.in"
    assert masked["api_key"] == "***REDACTED***"
    assert masked["Authorization"] == "***REDACTED***"


def test_wati_webhook_auth_dedup_events_and_outbox_lifecycle(monkeypatch):
    settings = get_settings()
    secret = f"wati-sec-{uuid.uuid4().hex}"
    auth_phone = f"+9197{str(uuid.uuid4().int)[:8]}"
    auth_digits = auth_phone.lstrip("+")
    local_id = f"wati-local-{uuid.uuid4().hex[:10]}"
    wamid = f"wamid.wati.{uuid.uuid4().hex[:12]}"
    local_fail_id = f"wati-fail-{uuid.uuid4().hex[:10]}"
    wamid_fail = f"wamid.wati.fail.{uuid.uuid4().hex[:10]}"
    syn_roll = f"IA-WATI-{uuid.uuid4().hex[:6].upper()}"
    idem_ok = f"wati-ack:{syn_roll}:ok"
    idem_fail = f"wati-ack:{syn_roll}:fail"
    created_event_keys: list[str] = []

    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "wati_mode", "sandbox")
    monkeypatch.setattr(settings, "wati_webhook_secret", secret)
    monkeypatch.setattr(settings, "wati_base_url", "https://live-mt-server.wati.io")
    monkeypatch.setattr(settings, "wati_api_key", "dummy-v3-token")
    monkeypatch.setattr(settings, "wati_sandbox_test_number", auth_phone)
    monkeypatch.setattr(settings, "whatsapp_send_enabled", True)

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            ensure_wati_schema(cur)
            cur.execute(
                """
                INSERT INTO whatsapp_consent_records (phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at)
                VALUES (%s, TRUE, FALSE, 'wati_pytest', NOW(), NOW())
                ON CONFLICT (phone) DO UPDATE SET consent_granted = TRUE, opt_out = FALSE, updated_at = NOW()
                """,
                (auth_phone,),
            )
            cur.execute(
                """
                INSERT INTO whatsapp_outbox (idempotency_key, ia_number, masked_phone, template_name, body_params, status, wamid, provider, local_message_id)
                VALUES
                    (%s, %s, '+91******0001', 'sandbox_session_text', '[]'::jsonb, 'api_accepted', %s, 'wati_v3', %s),
                    (%s, %s, '+91******0001', 'payment_acknowledgement', '[]'::jsonb, 'api_accepted', %s, 'wati_v3', %s)
                """,
                (idem_ok, syn_roll, wamid, local_id, idem_fail, syn_roll, wamid_fail, local_fail_id),
            )

    try:
        # 1. Missing or invalid auth -> 401 Fail-Closed
        unauth_payload = {"eventType": "message", "id": f"unauth-{uuid.uuid4().hex[:8]}", "waId": auth_digits, "text": "Hi"}
        r_missing = client.post("/api/v1/webhooks/wati", json=unauth_payload)
        assert r_missing.status_code == 401

        r_bad_sig = client.post(
            "/api/v1/webhooks/wati",
            content=json.dumps(unauth_payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Wati-Signature": "sha256=deadbeef"},
        )
        assert r_bad_sig.status_code == 401

        # 2. Delivered event authenticated via HMAC header
        ev_deliv = {
            "eventType": "sentMessageDELIVERED_v2",
            "statusString": "Delivered",
            "localMessageId": local_id,
            "id": f"wati-id-{uuid.uuid4().hex[:8]}",
            "whatsappMessageId": wamid,
            "timestamp": "1764238453",
            "channelPhoneNumber": "17435002445",
        }
        raw_deliv = json.dumps(ev_deliv).encode("utf-8")
        r_deliv = client.post(
            "/api/v1/webhooks/wati",
            content=raw_deliv,
            headers={"Content-Type": "application/json", "X-Wati-Signature": _hmac_sig(secret, raw_deliv)},
        )
        assert r_deliv.status_code == 200, r_deliv.text
        assert r_deliv.json()["events_processed"] == 1
        assert r_deliv.json()["statuses_updated"] == 1
        created_event_keys.append(r_deliv.json()["results"][0]["event_key"])

        # 3. Read event authenticated via URL query token (standard WATI dashboard webhook pattern)
        ev_read = {
            "eventType": "sentMessageREAD_v2",
            "statusString": "Read",
            "localMessageId": local_id,
            "id": f"wati-id-{uuid.uuid4().hex[:8]}",
            "whatsappMessageId": wamid,
            "timestamp": "1764238500",
        }
        r_read = client.post(f"/api/v1/webhooks/wati?token={secret}", json=ev_read)
        assert r_read.status_code == 200, r_read.text
        assert r_read.json()["statuses_updated"] == 1
        created_event_keys.append(r_read.json()["results"][0]["event_key"])

        # 4. Duplicate retry of same Read event -> 200 duplicate_ignored (no duplicate side effects)
        r_dup = client.post(f"/api/v1/webhooks/wati?token={secret}", json=ev_read)
        assert r_dup.status_code == 200
        assert r_dup.json()["duplicates_ignored"] == 1
        assert r_dup.json()["events_processed"] == 0

        # 5. Conflicting replay with same event_key -> 409 Conflict
        ev_read_tampered = {**ev_read, "conversationId": "tampered-conv"}
        r_conflict = client.post(f"/api/v1/webhooks/wati?token={secret}", json=ev_read_tampered)
        assert r_conflict.status_code == 409

        # 6. Out-of-order late delivered callback must NOT regress 'read' -> 'delivered'
        ev_late = {**ev_deliv, "timestamp": "1764238600"}
        r_late = client.post(
            "/api/v1/webhooks/wati",
            json=ev_late,
            headers={"Authorization": f"Bearer {secret}"},
        )
        assert r_late.status_code == 200
        assert r_late.json()["statuses_updated"] == 0
        created_event_keys.append(r_late.json()["results"][0]["event_key"])

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM whatsapp_outbox WHERE idempotency_key = %s", (idem_ok,))
                assert cur.fetchone()["status"] == "read"

        # 7. Failure event (`templateMessageFailed`) via X-Wati-Webhook-Secret updates outbox with error details
        ev_fail = {
            "eventType": "templateMessageFailed",
            "statusString": "Failed",
            "localMessageId": local_fail_id,
            "whatsappMessageId": wamid_fail,
            "failedCode": "131026",
            "failedDetail": "Message undeliverable",
            "timestamp": "1764238700",
        }
        r_fail = client.post(
            "/api/v1/webhooks/wati",
            json=ev_fail,
            headers={"X-Wati-Webhook-Secret": secret},
        )
        assert r_fail.status_code == 200
        assert r_fail.json()["statuses_updated"] == 1
        created_event_keys.append(r_fail.json()["results"][0]["event_key"])

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT status, last_error FROM whatsapp_outbox WHERE idempotency_key = %s", (idem_fail,))
                f_row = cur.fetchone()
                assert f_row["status"] == "failed"
                assert "131026" in f_row["last_error"]

        # 8. Incoming message (`message_bsuid` + `message` with STOP opt-out)
        ev_bsuid = {
            "eventType": "message_bsuid",
            "id": f"bsuid-{uuid.uuid4().hex[:8]}",
            "text": "Hello from BSUID",
            "bsuid": "HK.123456789",
            "senderName": "Alice",
            "owner": False,
            "timestamp": "1764238800",
        }
        r_bsuid = client.post(f"/api/v1/webhooks/wati?token={secret}", json=ev_bsuid)
        assert r_bsuid.status_code == 200
        assert r_bsuid.json()["inbound_processed"] == 1
        created_event_keys.append(r_bsuid.json()["results"][0]["event_key"])

        ev_stop = {
            "eventType": "message",
            "id": f"inb-{uuid.uuid4().hex[:8]}",
            "whatsappMessageId": f"wamid.inb.{uuid.uuid4().hex[:8]}",
            "waId": auth_digits,
            "senderName": "Test Parent",
            "text": "STOP",
            "owner": False,
            "timestamp": "1764238810",
        }
        r_stop = client.post(f"/api/v1/webhooks/wati?token={secret}", json=ev_stop)
        assert r_stop.status_code == 200
        assert r_stop.json()["inbound_processed"] == 1
        assert r_stop.json()["opt_outs_processed"] == 1
        created_event_keys.append(r_stop.json()["results"][0]["event_key"])

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT consent_granted, opt_out, consent_source FROM whatsapp_consent_records WHERE phone = %s", (auth_phone,))
                c_row = cur.fetchone()
                assert c_row["consent_granted"] is False
                assert c_row["opt_out"] is True
                assert c_row["consent_source"] == "wati_inbound_stop"

        # 9. Admin inspection endpoints stay protected and mask PII
        assert client.get("/api/v1/wati/webhook-events").status_code == 401
        r_events = client.get("/api/v1/wati/webhook-events", headers=_admin_hdr())
        assert r_events.status_code == 200
        stop_evs = [e for e in r_events.json()["events"] if e["event_key"] == created_event_keys[-1]]
        assert len(stop_evs) == 1
        assert stop_evs[0]["sender_masked"] == f"+91******{auth_digits[-4:]}"
        assert stop_evs[0]["raw_payload_masked"]["waId"] == f"+91******{auth_digits[-4:]}"
        assert stop_evs[0]["raw_payload_masked"]["senderName"] == "T***"

        # 10. Integrations status preserves Meta WhatsApp alongside WATI Sandbox
        r_status = client.get("/api/v1/integrations/status", headers=_admin_hdr())
        assert r_status.status_code == 200
        keys = {i["key"] for i in r_status.json()["integrations"]}
        assert "whatsapp" in keys and "wati_sandbox" in keys
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM whatsapp_consent_records WHERE phone = %s", (auth_phone,))
                if created_event_keys:
                    cur.execute("DELETE FROM wati_webhook_events WHERE event_key = ANY(%s)", (created_event_keys,))
                cur.execute("DELETE FROM wati_webhook_events WHERE processing_status = 'rejected' AND raw_payload_masked->>'id' LIKE 'unauth-%'")


def test_wati_sample_callback_isolation_and_repeated_triggers(monkeypatch):
    """
    Verify WATI UI 'Trigger sample callback' payloads reusing placeholder IDs
    (`message.Id`, `message.WhatsappMessageId`, `message.Time`) with different `created`
    timestamps return 200 without 409 conflicts or real side effects, while real events
    keep strict duplicate/replay protection and sent/delivered/read/failed handling.
    """
    settings = get_settings()
    secret = f"wati-sample-sec-{uuid.uuid4().hex}"
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "wati_mode", "sandbox")
    monkeypatch.setattr(settings, "wati_webhook_secret", secret)

    sample_1 = {
        "id": "message.Id",
        "created": f"2026-12-10T07:41:19.{uuid.uuid4().int % 1000000:06d}Z",
        "whatsappMessageId": "message.WhatsappMessageId",
        "conversationId": "message.ConversationId",
        "ticketId": "message.TicketId",
        "text": "text",
        "type": "type",
        "timestamp": "message.Time",
        "owner": False,
        "eventType": "message",
        "statusString": "statusString",
        "operatorName": "message.OperatorName",
        "operatorEmail": "operatorEmail",
        "waId": "waPhone",
        "senderName": "senderName",
    }
    sample_2 = {**sample_1, "created": f"2026-12-10T07:42:30.{uuid.uuid4().int % 1000000:06d}Z", "text": "STOP"}
    real_sent = {
        "eventType": "templateMessageSent_v2",
        "statusString": "SENT",
        "id": f"real-id-{uuid.uuid4().hex[:10]}",
        "whatsappMessageId": f"wamid.real.{uuid.uuid4().hex[:12]}",
        "localMessageId": f"local-real-{uuid.uuid4().hex[:10]}",
        "timestamp": "1765352000",
        "waId": "919876543210",
    }

    assert is_wati_sample_callback(sample_1) is True
    assert is_wati_sample_callback(sample_2) is True
    assert is_wati_sample_callback({"id": "<wati-message-id>", "eventType": "sessionMessageFailed"}) is True
    assert is_wati_sample_callback(real_sent) is False

    created_keys: list[str] = []
    try:
        # Unauthenticated sample callback still rejected with 401
        r_unauth = client.post("/api/v1/webhooks/wati", json=sample_1)
        assert r_unauth.status_code == 401

        # First authenticated WATI sample callback -> 200 sample_accepted, zero real side effects
        r1 = client.post(f"/api/v1/webhooks/wati?token={secret}", json=sample_1)
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert b1["status"] == "sample_accepted"
        assert b1["samples_ignored"] == 1
        assert b1["events_processed"] == 0
        assert b1["statuses_updated"] == 0
        assert b1["inbound_processed"] == 0
        assert b1["opt_outs_processed"] == 0
        assert b1["results"][0]["event_key"].startswith("wati_sample:")
        created_keys.append(b1["results"][0]["event_key"])

        # Second WATI sample callback reusing exact placeholder IDs with new `created` -> 200 (never 409!)
        r2 = client.post(f"/api/v1/webhooks/wati?token={secret}", json=sample_2)
        assert r2.status_code == 200, r2.text
        b2 = r2.json()
        assert b2["status"] == "sample_accepted"
        assert b2["samples_ignored"] == 1
        assert b2["opt_outs_processed"] == 0  # Even "STOP" in sample must never touch consent records
        created_keys.append(b2["results"][0]["event_key"])

        # Exact identical sample replay -> 200 duplicate_ignored
        r2_dup = client.post(f"/api/v1/webhooks/wati?token={secret}", json=sample_2)
        assert r2_dup.status_code == 200
        assert r2_dup.json()["duplicates_ignored"] == 1

        # Real sent event still uses strict non-sample key and rejects tampered replay with 409
        r_real = client.post(f"/api/v1/webhooks/wati?token={secret}", json=real_sent)
        assert r_real.status_code == 200
        assert r_real.json()["events_processed"] == 1
        assert r_real.json()["results"][0]["outbox_status"] == "api_accepted"
        created_keys.append(r_real.json()["results"][0]["event_key"])

        r_real_tampered = client.post(
            f"/api/v1/webhooks/wati?token={secret}",
            json={**real_sent, "conversationId": "tampered-real-conv"},
        )
        assert r_real_tampered.status_code == 409

        # WATI v3 session send stores WATI internal `id` in outbox; webhook delivers both `id` and `whatsappMessageId`
        # with `localMessageId: null` -> must correlate via `wati_msg_id`, upgrade `wamid`, and track read > delivered
        wati_internal_id = f"6b1a{uuid.uuid4().hex[:20]}"
        real_wamid = f"wamid.HBgM.{uuid.uuid4().hex[:16]}"
        corr_idem = f"wati-corr:{uuid.uuid4().hex[:8]}"
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO whatsapp_outbox (idempotency_key, ia_number, masked_phone, template_name, body_params, status, wamid, provider, local_message_id)
                    VALUES (%s, 'IA-TEST-CORR', '+91******6555', 'sandbox_session_text', '[]'::jsonb, 'api_accepted', %s, 'wati_v3', %s)
                    """,
                    (corr_idem, wati_internal_id, corr_idem),
                )
        try:
            r_c_read = client.post(
                f"/api/v1/webhooks/wati?token={secret}",
                json={
                    "eventType": "sentMessageREAD",
                    "statusString": "Read",
                    "id": wati_internal_id,
                    "whatsappMessageId": real_wamid,
                    "localMessageId": None,
                    "timestamp": "1796889235",
                },
            )
            assert r_c_read.status_code == 200 and r_c_read.json()["statuses_updated"] == 1
            created_keys.append(r_c_read.json()["results"][0]["event_key"])

            # Late out-of-order delivered must NOT regress read -> delivered
            r_c_deliv = client.post(
                f"/api/v1/webhooks/wati?token={secret}",
                json={
                    "eventType": "sentMessageDELIVERED",
                    "statusString": "Delivered",
                    "id": wati_internal_id,
                    "whatsappMessageId": real_wamid,
                    "localMessageId": None,
                    "timestamp": "1796889235",
                },
            )
            assert r_c_deliv.status_code == 200 and r_c_deliv.json()["statuses_updated"] == 0
            created_keys.append(r_c_deliv.json()["results"][0]["event_key"])

            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT status, wamid FROM whatsapp_outbox WHERE idempotency_key = %s", (corr_idem,))
                    row_c = cur.fetchone()
                    assert row_c["status"] == "read"
                    assert row_c["wamid"] == real_wamid
        finally:
            with get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM whatsapp_outbox WHERE idempotency_key = %s", (corr_idem,))

        # Stored sample events are marked sample_ignored in PostgreSQL
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT processing_status FROM wati_webhook_events WHERE event_key = %s",
                    (created_keys[0],),
                )
                assert cur.fetchone()["processing_status"] == "sample_ignored"
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                if created_keys:
                    cur.execute("DELETE FROM wati_webhook_events WHERE event_key = ANY(%s)", (created_keys,))
                cur.execute("DELETE FROM wati_webhook_events WHERE processing_status = 'rejected' AND raw_payload_masked->>'id' = 'message.Id'")


def test_wati_v3_client_safety_gates_and_allowlist(monkeypatch):
    settings = get_settings()
    auth_phone = f"+9195{str(uuid.uuid4().int)[:8]}"
    other_phone = f"+9194{str(uuid.uuid4().int)[:8]}"
    syn_roll = f"IA-WATITEST-{uuid.uuid4().hex[:6].upper()}"

    monkeypatch.setattr(settings, "wati_mode", "sandbox")
    monkeypatch.setattr(settings, "wati_base_url", "https://live-mt-server.wati.io")
    monkeypatch.setattr(settings, "wati_api_key", "wati-v3-secret-key")
    monkeypatch.setattr(settings, "wati_sandbox_test_number", auth_phone)
    monkeypatch.setattr(settings, "whatsapp_test_recipients", auth_phone)

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            ensure_wati_schema(cur)
            for p in (auth_phone, other_phone):
                cur.execute(
                    """
                    INSERT INTO whatsapp_consent_records (phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at)
                    VALUES (%s, TRUE, FALSE, 'wati_client_test', NOW(), NOW())
                    ON CONFLICT (phone) DO UPDATE SET consent_granted = TRUE, opt_out = FALSE, updated_at = NOW()
                    """,
                    (p,),
                )

    wati = WatiClient()
    try:
        # 1. Historical student is permanently blocked
        hist_res = asyncio.run(
            wati.send_sandbox_text_message(
                to_phone=auth_phone,
                text="Should not send",
                consent_granted=True,
                ia_number="IA100",
                idempotency_key=f"wati-hist-{uuid.uuid4().hex[:8]}",
            )
        )
        assert hist_res["status"] == "skipped_historical_student"

        # 2. WHATSAPP_SEND_ENABLED=false blocks all outbound WATI API calls
        monkeypatch.setattr(settings, "whatsapp_send_enabled", False)
        gate_res = asyncio.run(
            wati.send_sandbox_text_message(
                to_phone=auth_phone,
                text="Safe hold check",
                consent_granted=True,
                ia_number=syn_roll,
                idempotency_key=f"wati-gate-{uuid.uuid4().hex[:8]}",
            )
        )
        assert gate_res["status"] == "skipped_send_disabled"

        # 3. Real / unapproved phone number blocked by sandbox allowlist even when send is enabled
        monkeypatch.setattr(settings, "whatsapp_send_enabled", True)
        blocked_res = asyncio.run(
            wati.send_sandbox_text_message(
                to_phone=other_phone,
                text="Real student phone blocked",
                consent_granted=True,
                ia_number=syn_roll,
                idempotency_key=f"wati-block-{uuid.uuid4().hex[:8]}",
            )
        )
        assert blocked_res["status"] == "blocked_not_allowlisted"

        # 4. Authorized test number uses WATI API v3 endpoint `/api/ext/v3/conversations/messages/text` with `sandbox:<digits>`
        captured: list[dict] = []

        class _MockResp:
            status_code = 200
            content = b'{"message": {"id": "wati-m1", "whatsappMessageId": "wamid.sandbox.1"}}'

            def raise_for_status(self):
                return None

            def json(self):
                return json.loads(self.content.decode())

        async def _fake_post(self_client, url, json=None, headers=None, **kwargs):
            captured.append({"url": url, "json": json, "headers": headers})
            return _MockResp()

        with patch("integrations.wati.httpx.AsyncClient.post", new=_fake_post):
            send_res = asyncio.run(
                wati.send_sandbox_text_message(
                    to_phone=auth_phone,
                    text="Authorized sandbox test",
                    consent_granted=True,
                    ia_number=syn_roll,
                    idempotency_key=f"wati-send-{uuid.uuid4().hex[:8]}",
                )
            )
        assert send_res["status"] == "api_accepted"
        assert send_res["message_id"] == "wamid.sandbox.1"
        assert len(captured) == 1
        assert captured[0]["url"] == "https://live-mt-server.wati.io/api/ext/v3/conversations/messages/text"
        assert captured[0]["json"]["target"] == f"sandbox:{auth_phone.lstrip('+')}"
        assert captured[0]["headers"]["Authorization"] == "Bearer wati-v3-secret-key"

        # 5. Template API v3 uses `/api/ext/v3/messageTemplates/send` and verify_connection uses `/api/ext/v3/channels`
        tpl_captured: list[dict] = []

        class _TplResp:
            status_code = 200
            content = b'{"success": true, "recipients": [{"id": "rec-1", "whatsappMessageId": "wamid.tpl.1", "errors": []}]}'

            def raise_for_status(self):
                return None

            def json(self):
                return json.loads(self.content.decode())

        async def _fake_tpl_post(self_client, url, json=None, headers=None, **kwargs):
            tpl_captured.append({"url": url, "json": json})
            return _TplResp()

        with patch("integrations.wati.httpx.AsyncClient.post", new=_fake_tpl_post):
            tpl_res = asyncio.run(
                wati.send_template_message_v3(
                    to_phone=auth_phone,
                    template_name="payment_acknowledgement",
                    custom_params=[{"name": "parent_name", "value": "Test Parent"}],
                    consent_granted=True,
                    ia_number=syn_roll,
                    idempotency_key=f"wati-tpl-{uuid.uuid4().hex[:8]}",
                )
            )
        assert tpl_res["status"] == "api_accepted"
        assert tpl_captured[0]["url"] == "https://live-mt-server.wati.io/api/ext/v3/messageTemplates/send"

        conn_captured: list[dict] = []

        class _ChannelsResp:
            status_code = 200
            content = b'{"channels": [{"id": "ch-1", "name": "Sandbox", "channel": "WhatsApp"}]}'

            def json(self):
                return json.loads(self.content.decode())

        async def _fake_get(self_client, url, headers=None, **kwargs):
            conn_captured.append({"url": url, "headers": headers})
            return _ChannelsResp()

        with patch("integrations.wati.httpx.AsyncClient.get", new=_fake_get):
            vc_res = asyncio.run(wati.verify_connection())
        assert vc_res["ok"] is True
        assert conn_captured[0]["url"] == "https://live-mt-server.wati.io/api/ext/v3/channels?page_number=1&page_size=10"
        assert conn_captured[0]["headers"]["Authorization"] == "Bearer wati-v3-secret-key"

        # 6. Admin sandbox-test endpoint blocks missing confirm_send and historical student phone
        hdr = _admin_hdr()
        assert client.post("/api/v1/wati/sandbox-test", headers=hdr, json={"to_phone": auth_phone, "confirm_send": False}).status_code == 400
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT parent_phone FROM students WHERE ia_number = 'IA100' LIMIT 1")
                hist_stu = cur.fetchone()
        if hist_stu and hist_stu.get("parent_phone"):
            r_hist_api = client.post(
                "/api/v1/wati/sandbox-test",
                headers=hdr,
                json={"to_phone": hist_stu["parent_phone"], "confirm_send": True},
            )
            assert r_hist_api.status_code == 403
    finally:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM whatsapp_outbox WHERE ia_number = %s", (syn_roll,))
                cur.execute("DELETE FROM whatsapp_consent_records WHERE phone IN (%s, %s)", (auth_phone, other_phone))
