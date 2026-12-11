"""
Persistent WATI Webhook Processor (WATI API v3 / v2 Event Payloads).

Handles WATI webhooks cleanly while keeping Meta WhatsApp Cloud API untouched:
- Supports incoming messages (`message`, `message_bsuid`, `newContactMessageReceived`,
  `newContactMessageReceived_bsuid`, `sentMessageREPLIED_v2`) including opt-out keyword capture.
- Supports delivery, read, and failure events (`sentMessageSENT`, `templateMessageSent*`,
  `sessionMessageSent*`, `sentMessageDELIVERED*`, `sentMessageREAD*`,
  `templateMessageFailed`, `sessionMessageFailed`, `sentMessageFAILED`).
- Persists deduplicated events in `wati_webhook_events` using a unique `event_key`
  and `payload_hash` conflict detection, masking all phones and secrets before storage.
- Updates `whatsapp_outbox` with monotonic state progression so out-of-order late
  callbacks never regress a `read` or `delivered` message back to an earlier state.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Optional

from api.db import get_db_conn
from api.security import mask_phone, mask_pii_payload, normalize_indian_phone, sanitize_text


class ConflictingWatiEventError(ValueError):
    """Raised when an existing WATI webhook event_key is replayed with a different payload."""


_INBOUND_EVENTS = {
    "message",
    "message_bsuid",
    "newcontactmessagereceived",
    "newcontactmessagereceived_bsuid",
    "sentmessagereplied",
    "sentmessagereplied_v2",
}

_DELIVERED_EVENTS = {
    "sentmessagedelivered",
    "sentmessagedelivered_v2",
}

_READ_EVENTS = {
    "sentmessageread",
    "sentmessageread_v2",
}

_SENT_EVENTS = {
    "sentmessagesent",
    "templatemessagesent",
    "templatemessagesent_v2",
    "templatemessagesent_bsuid",
    "templatemessagesent_v2_bsuid",
    "sessionmessagesent",
    "sessionmessagesent_v2",
    "sessionmessagesent_bsuid",
    "sessionmessagesent_v2_bsuid",
}

_FAILED_EVENTS = {
    "templatemessagefailed",
    "sessionmessagefailed",
    "sentmessagefailed",
}

_STATUS_RANK = {
    "pending": 0,
    "skipped_send_disabled": 0,
    "needs_reconciliation": 0,
    "failed": 1,
    "api_accepted": 2,
    "sent": 2,
    "delivered": 3,
    "read": 4,
}


def ensure_wati_schema(cur) -> None:
    """Idempotently ensure WATI webhook and outbox columns/tables exist."""
    cur.execute(
        "ALTER TABLE whatsapp_outbox ADD COLUMN IF NOT EXISTS provider TEXT NOT NULL DEFAULT 'meta_cloud'"
    )
    cur.execute("ALTER TABLE whatsapp_outbox ADD COLUMN IF NOT EXISTS local_message_id TEXT")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_wa_outbox_local_message_id ON whatsapp_outbox (local_message_id)")
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS wati_webhook_events (
            id BIGSERIAL PRIMARY KEY,
            event_key TEXT UNIQUE NOT NULL,
            payload_hash TEXT NOT NULL,
            event_type TEXT NOT NULL,
            status_string TEXT,
            wati_message_id TEXT,
            local_message_id TEXT,
            whatsapp_message_id TEXT,
            conversation_id TEXT,
            channel_phone_masked TEXT,
            sender_masked TEXT,
            bsuid TEXT,
            signature_verified BOOLEAN NOT NULL DEFAULT FALSE,
            auth_method TEXT,
            processing_status TEXT NOT NULL DEFAULT 'received',
            error_code TEXT,
            error_message TEXT,
            raw_payload_masked JSONB NOT NULL DEFAULT '{}'::jsonb,
            received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            processed_at TIMESTAMPTZ
        )
        """
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_wati_webhook_type_received ON wati_webhook_events (event_type, received_at DESC)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_wati_webhook_wamid ON wati_webhook_events (whatsapp_message_id)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_wati_webhook_local_id ON wati_webhook_events (local_message_id)"
    )


def record_rejected_wati_webhook(raw_bytes: bytes, auth_method: str, reason: str) -> None:
    """Best-effort masked security audit entry for rejected WATI webhook requests."""
    try:
        parsed = json.loads(raw_bytes.decode("utf-8")) if raw_bytes else {}
    except Exception:
        parsed = {"raw_bytes_len": len(raw_bytes or b"")}
    if not isinstance(parsed, dict):
        parsed = {"items_count": len(parsed) if isinstance(parsed, list) else 1}
    masked = mask_pii_payload(parsed)
    payload_hash = hashlib.sha256(raw_bytes or b"").hexdigest()
    ev_type = sanitize_text(str(parsed.get("eventType") or "unknown"))[:64] or "unknown"
    ev_key = f"rejected:{ev_type}:{payload_hash[:24]}"
    try:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                ensure_wati_schema(cur)
                cur.execute(
                    """
                    INSERT INTO wati_webhook_events (
                        event_key, payload_hash, event_type, signature_verified, auth_method,
                        processing_status, error_message, raw_payload_masked, processed_at
                    )
                    VALUES (%s, %s, %s, FALSE, %s, 'rejected', %s, %s::jsonb, NOW())
                    ON CONFLICT (event_key) DO NOTHING
                    """,
                    (ev_key, payload_hash, ev_type, auth_method, reason[:300], json.dumps(masked, default=str)),
                )
    except Exception:
        pass


def _extract_inbound_text(item: dict[str, Any]) -> str:
    direct = item.get("text")
    if isinstance(direct, str) and direct.strip():
        return sanitize_text(direct.strip())
    for key in ("interactiveButtonReply", "buttonReply", "listReply"):
        obj = item.get(key)
        if isinstance(obj, dict):
            val = obj.get("title") or obj.get("text") or obj.get("id")
            if val:
                return sanitize_text(str(val).strip())
    return ""


def _classify_wati_event(item: dict[str, Any]) -> tuple[str, Optional[str]]:
    ev_type = str(item.get("eventType") or item.get("event_type") or "").strip()
    ev_lower = ev_type.lower()
    status_str = str(item.get("statusString") or item.get("status") or "").strip().upper()

    if ev_lower in _FAILED_EVENTS or status_str == "FAILED":
        return "failure", "failed"
    if ev_lower in _READ_EVENTS or status_str == "READ":
        return "status_read", "read"
    if ev_lower in _DELIVERED_EVENTS or status_str == "DELIVERED":
        return "status_delivered", "delivered"
    if ev_lower in _INBOUND_EVENTS or (item.get("owner") is False and ev_lower not in _SENT_EVENTS):
        return "inbound", None
    if ev_lower in _SENT_EVENTS or status_str == "SENT":
        return "status_sent", "api_accepted"
    return "other", None


_PLACEHOLDER_DOTTED_RE = re.compile(
    r"^(?:message|template|session|contact|chat|event)\.[A-Za-z][A-Za-z0-9_]*$"
)
_PLACEHOLDER_BRACKET_RE = re.compile(r"^<[^<>]+>$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}")
_LITERAL_PLACEHOLDERS = {
    "statusString": {"statusstring"},
    "operatorEmail": {"operatoremail"},
    "operatorName": {"operatorname"},
    "senderName": {"sendername"},
    "type": {"type"},
    "waId": {"waid", "waphone", "phone", "whatsappnumber", "phonenumber"},
    "whatsappMessageId": {"whatsappmessageid"},
    "localMessageId": {"localmessageid"},
    "id": {"id"},
    "conversationId": {"conversationid"},
    "ticketId": {"ticketid"},
}


def is_wati_sample_callback(item: dict[str, Any]) -> bool:
    """
    Detect WATI synthetic sample/test callbacks (e.g. 'Trigger sample callback')
    that reuse placeholder strings like `message.Id`, `message.WhatsappMessageId`,
    `message.Time`, `statusString`, `waPhone`, etc. while changing only `created`.
    Never matches real WhatsApp webhook payloads.
    """
    for field in (
        "id",
        "whatsappMessageId",
        "localMessageId",
        "conversationId",
        "ticketId",
        "timestamp",
        "operatorName",
        "assignedId",
    ):
        val = str(item.get(field) or "").strip()
        if not val:
            continue
        if _PLACEHOLDER_DOTTED_RE.match(val) or _PLACEHOLDER_BRACKET_RE.match(val):
            return True

    ts = str(item.get("timestamp") or "").strip()
    if ts and not ts.isdigit() and not _ISO_DATE_RE.match(ts):
        return True

    literal_hits = 0
    for field, markers in _LITERAL_PLACEHOLDERS.items():
        val = str(item.get(field) or "").strip().lower()
        if val and val in markers:
            literal_hits += 1
    return literal_hits >= 2


def _build_event_key(item: dict[str, Any], payload_hash: str, *, is_sample: bool = False) -> str:
    ev_type = str(item.get("eventType") or item.get("event_type") or "unknown").strip() or "unknown"
    if is_sample:
        return f"wati_sample:{ev_type}:{payload_hash[:24]}"
    status_part = str(item.get("statusString") or item.get("status") or "").strip()
    ts_part = str(item.get("timestamp") or item.get("created") or "").strip()
    msg_part = str(
        item.get("whatsappMessageId")
        or item.get("id")
        or item.get("localMessageId")
        or ""
    ).strip()
    if msg_part:
        return f"wati:{ev_type}:{msg_part}:{ts_part}:{status_part}"
    return f"wati:{ev_type}:{payload_hash[:24]}"


def _update_outbox_status_monotonic(
    cur,
    *,
    target_status: str,
    wamid: Optional[str],
    wati_msg_id: Optional[str] = None,
    local_msg_id: Optional[str] = None,
    error_message: Optional[str] = None,
) -> int:
    conditions: list[str] = []
    params: list[Any] = []
    if wamid:
        conditions.append("wamid = %s")
        params.append(wamid)
    if wati_msg_id and wati_msg_id != wamid:
        conditions.append("wamid = %s")
        params.append(wati_msg_id)
        conditions.append("local_message_id = %s")
        params.append(wati_msg_id)
    if local_msg_id:
        conditions.append("(local_message_id = %s OR idempotency_key = %s)")
        params.extend([local_msg_id, local_msg_id])
    if not conditions:
        return 0
    cur.execute(
        f"""
        SELECT id, status, wamid
        FROM whatsapp_outbox
        WHERE {' OR '.join(conditions)}
        ORDER BY created_at DESC
        LIMIT 5
        """,
        tuple(params),
    )
    rows = cur.fetchall()
    updated = 0
    new_rank = _STATUS_RANK.get(target_status, 1)
    canonical_wamid = wamid or wati_msg_id
    for row in rows:
        cur_status = str(row.get("status") or "pending")
        cur_rank = _STATUS_RANK.get(cur_status, 0)
        # Never let a late callback regress delivered/read to sent/accepted/failed.
        if cur_rank >= 3 and new_rank < cur_rank:
            continue
        if target_status != "failed" and new_rank < cur_rank:
            continue
        next_wamid = canonical_wamid if (not row.get("wamid") or (wati_msg_id and row.get("wamid") == wati_msg_id and wamid)) else row.get("wamid")
        cur.execute(
            """
            UPDATE whatsapp_outbox
            SET status = %s,
                wamid = %s,
                last_error = COALESCE(%s, last_error),
                updated_at = NOW()
            WHERE id = %s
            """,
            (target_status, next_wamid, error_message, row["id"]),
        )
        updated += 1
    return updated


async def process_wati_webhook_event(
    payload: dict[str, Any] | list[dict[str, Any]],
    *,
    raw_bytes: Optional[bytes] = None,
    auth_method: str = "verified",
) -> dict[str, Any]:
    items = payload if isinstance(payload, list) else [payload]
    if not items:
        raise ValueError("Empty WATI webhook payload")

    processed = 0
    samples_ignored = 0
    duplicates_ignored = 0
    statuses_updated = 0
    inbound_processed = 0
    opt_outs_processed = 0
    results: list[dict[str, Any]] = []

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError("Each WATI webhook event must be a JSON object")

        item_bytes = (
            raw_bytes
            if (raw_bytes is not None and not isinstance(payload, list) and idx == 0)
            else json.dumps(item, sort_keys=True, default=str).encode("utf-8")
        )
        payload_hash = hashlib.sha256(item_bytes).hexdigest()
        ev_type = sanitize_text(str(item.get("eventType") or item.get("event_type") or "unknown").strip()) or "unknown"
        status_str = sanitize_text(str(item.get("statusString") or item.get("status") or "").strip()) or None
        wati_msg_id = str(item.get("id") or "").strip() or None
        local_msg_id = str(item.get("localMessageId") or "").strip() or None
        wamid = str(item.get("whatsappMessageId") or "").strip() or None
        conversation_id = str(item.get("conversationId") or "").strip() or None
        bsuid = str(item.get("bsuid") or "").strip() or None
        raw_wa_id = str(item.get("waId") or "").strip()
        raw_channel_phone = str(item.get("channelPhoneNumber") or "").strip()
        sender_masked = mask_phone(raw_wa_id) if raw_wa_id else None
        channel_masked = mask_phone(raw_channel_phone) if raw_channel_phone else None

        is_sample = is_wati_sample_callback(item)
        ev_key = _build_event_key(item, payload_hash, is_sample=is_sample)
        category, outbox_target_status = ("sample", None) if is_sample else _classify_wati_event(item)
        failed_code = sanitize_text(str(item.get("failedCode") or "").strip()) or None
        failed_detail = sanitize_text(str(item.get("failedDetail") or "").strip()) or None
        err_msg = None
        if not is_sample and category == "failure" and (failed_code or failed_detail):
            err_msg = f"[{failed_code or 'WATI_ERR'}] {failed_detail or 'Delivery failed'}"[:400]

        masked_payload = mask_pii_payload(item)
        if masked_payload.get("senderName"):
            sn = str(masked_payload["senderName"])
            masked_payload["senderName"] = f"{sn[:1]}***" if len(sn) > 1 else "***"

        proc_status = "sample_ignored" if is_sample else "processed"

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                ensure_wati_schema(cur)
                cur.execute(
                    "SELECT payload_hash, processing_status FROM wati_webhook_events WHERE event_key = %s LIMIT 1",
                    (ev_key,),
                )
                existing = cur.fetchone()
                if existing:
                    if not is_sample and existing["payload_hash"] != payload_hash:
                        raise ConflictingWatiEventError(f"Conflicting payload for event_key '{ev_key}'")
                    duplicates_ignored += 1
                    results.append(
                        {
                            "status": "duplicate_ignored",
                            "is_sample": is_sample,
                            "event_key": ev_key,
                            "event_type": ev_type,
                            "category": category,
                            "sender_masked": sender_masked,
                        }
                    )
                    continue

                cur.execute(
                    """
                    INSERT INTO wati_webhook_events (
                        event_key, payload_hash, event_type, status_string, wati_message_id,
                        local_message_id, whatsapp_message_id, conversation_id,
                        channel_phone_masked, sender_masked, bsuid, signature_verified,
                        auth_method, processing_status, error_code, error_message,
                        raw_payload_masked, processed_at
                    )
                    VALUES (
                        %s, %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, TRUE,
                        %s, %s, %s, %s,
                        %s::jsonb, NOW()
                    )
                    ON CONFLICT (event_key) DO NOTHING
                    """,
                    (
                        ev_key,
                        payload_hash,
                        ev_type,
                        status_str,
                        wati_msg_id,
                        local_msg_id,
                        wamid,
                        conversation_id,
                        channel_masked,
                        sender_masked,
                        bsuid,
                        auth_method,
                        proc_status,
                        failed_code,
                        err_msg,
                        json.dumps(masked_payload, default=str),
                    ),
                )
                if cur.rowcount == 0:
                    duplicates_ignored += 1
                    results.append(
                        {
                            "status": "duplicate_ignored",
                            "is_sample": is_sample,
                            "event_key": ev_key,
                            "event_type": ev_type,
                            "category": category,
                            "sender_masked": sender_masked,
                        }
                    )
                    continue

                if is_sample:
                    samples_ignored += 1
                    results.append(
                        {
                            "status": "sample_accepted",
                            "is_sample": True,
                            "event_key": ev_key,
                            "event_type": ev_type,
                            "category": "sample",
                            "outbox_status": None,
                            "sender_masked": sender_masked,
                        }
                    )
                    continue

                if outbox_target_status:
                    statuses_updated += _update_outbox_status_monotonic(
                        cur,
                        target_status=outbox_target_status,
                        wamid=wamid,
                        wati_msg_id=wati_msg_id,
                        local_msg_id=local_msg_id,
                        error_message=err_msg,
                    )

                if category == "inbound":
                    inbound_processed += 1
                    inbound_text = _extract_inbound_text(item).upper()
                    if raw_wa_id and inbound_text in ("STOP", "UNSUBSCRIBE", "OPTOUT", "OPT OUT"):
                        try:
                            norm_phone = normalize_indian_phone(raw_wa_id)
                        except ValueError:
                            norm_phone = f"+{raw_wa_id.lstrip('+')}"
                        cur.execute(
                            """
                            INSERT INTO whatsapp_consent_records (
                                phone, consent_granted, opt_out, consent_source, consent_timestamp, updated_at
                            )
                            VALUES (%s, FALSE, TRUE, 'wati_inbound_stop', NOW(), NOW())
                            ON CONFLICT (phone) DO UPDATE
                                SET consent_granted = FALSE,
                                    opt_out = TRUE,
                                    consent_source = 'wati_inbound_stop',
                                    updated_at = NOW()
                            """,
                            (norm_phone,),
                        )
                        opt_outs_processed += 1

                processed += 1
                results.append(
                    {
                        "status": "processed",
                        "is_sample": False,
                        "event_key": ev_key,
                        "event_type": ev_type,
                        "category": category,
                        "outbox_status": outbox_target_status,
                        "sender_masked": sender_masked,
                    }
                )

    if samples_ignored > 0 and processed == 0 and duplicates_ignored == 0:
        overall_status = "sample_accepted"
    elif processed > 0 or samples_ignored > 0 or duplicates_ignored == 0:
        overall_status = "ok"
    else:
        overall_status = "duplicate_ignored"

    return {
        "status": overall_status,
        "events_processed": processed,
        "samples_ignored": samples_ignored,
        "duplicates_ignored": duplicates_ignored,
        "statuses_updated": statuses_updated,
        "inbound_processed": inbound_processed,
        "opt_outs_processed": opt_outs_processed,
        "results": results,
    }
