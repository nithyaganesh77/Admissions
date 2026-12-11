"""
WATI API v3 & Sandbox Client.

Maintains strict separation from the existing Meta WhatsApp Cloud API adapter:
- Uses WATI API v3 endpoints (`/api/ext/v3/...`, without `{tenantId}` in paths)
  with `Authorization: Bearer <WATI_API_KEY>`.
- Supports WATI Sandbox targets (`sandbox:<digits>`) for text messages via
  `POST /api/ext/v3/conversations/messages/text` and v3 templates via
  `POST /api/ext/v3/messageTemplates/send`.
- Enforces safety gates identical to Meta WhatsApp Cloud API:
  1. Historical students are always blocked (`skipped_historical_student`).
  2. Authoritative consent + opt-out check (`whatsapp_consent_records`).
  3. Global `WHATSAPP_SEND_ENABLED=false` kill switch (`skipped_send_disabled`).
  4. Strict allowlist restriction in sandbox/mock modes to authorized test
     numbers (`WATI_SANDBOX_TEST_NUMBER` / `WHATSAPP_TEST_RECIPIENTS`).
  5. Idempotency deduplication and timeout reconciliation in `whatsapp_outbox`.
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from api.config import get_settings
from api.db import get_db_conn
from api.security import mask_phone, normalize_indian_phone


def normalize_wati_base_url(raw_url: str, *, allow_http: bool = False) -> str:
    """
    Normalize WATI_BASE_URL to origin only (e.g. `https://live-mt-server.wati.io`),
    stripping trailing slashes or `/api` / `/api/ext/v3` suffixes if provided.
    """
    cleaned = (raw_url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    for suffix in ("/api/ext/v3", "/api/ext", "/api/v1", "/api/v2", "/api"):
        if cleaned.lower().endswith(suffix):
            cleaned = cleaned[: -len(suffix)].rstrip("/")
            break
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError("WATI_BASE_URL must be a valid URL (e.g. https://live-mt-server.wati.io)")
    if parsed.scheme != "https" and not allow_http:
        raise ValueError("WATI_BASE_URL must use HTTPS")
    return f"{parsed.scheme}://{parsed.netloc}"


def _extract_digits(raw_phone: str) -> str:
    s = (raw_phone or "").strip()
    if s.lower().startswith("sandbox:"):
        s = s.split(":", 1)[1].strip()
    return re.sub(r"\D", "", s)


class WatiClient:
    """Read-only diagnostics and safety-gated v3 messaging client for WATI / WATI Sandbox."""

    def __init__(self) -> None:
        self.settings = get_settings()

    @property
    def mode(self) -> str:
        return (self.settings.wati_mode or "sandbox").strip().lower()

    def base_url(self) -> str:
        return normalize_wati_base_url(
            self.settings.wati_base_url,
            allow_http=(self.mode == "mock"),
        )

    def _auth_headers(self) -> dict[str, str]:
        token = (self.settings.wati_api_key or "").strip()
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    def allowlisted_test_numbers(self) -> set[str]:
        """Return authorized sandbox/test phone numbers (prefers WATI_SANDBOX_TEST_NUMBER, falls back to WHATSAPP_TEST_RECIPIENTS)."""
        raw = (self.settings.wati_sandbox_test_number or "").strip() or (
            self.settings.whatsapp_test_recipients or ""
        )
        allowed: set[str] = set()
        for entry in raw.split(","):
            item = entry.strip()
            if not item:
                continue
            digits = _extract_digits(item)
            try:
                norm = normalize_indian_phone(digits or item)
                allowed.add(norm)
                allowed.add(norm.lstrip("+"))
            except ValueError:
                if digits:
                    allowed.add(digits)
                    allowed.add(f"+{digits}")
                else:
                    allowed.add(item)
        return allowed

    def is_recipient_allowed(self, phone: str) -> bool:
        allowed = self.allowlisted_test_numbers()
        if not allowed:
            return False
        digits = _extract_digits(phone)
        candidates = {phone.strip(), digits, f"+{digits}" if digits else ""}
        try:
            norm = normalize_indian_phone(digits or phone)
            candidates.add(norm)
            candidates.add(norm.lstrip("+"))
        except ValueError:
            pass
        return any(c and c in allowed for c in candidates)

    def check_consent(self, phone: str, consent_granted: bool) -> tuple[bool, str]:
        if not consent_granted:
            return False, "skipped_no_authoritative_consent"
        digits = _extract_digits(phone)
        if not digits:
            return False, "invalid_recipient_phone"
        try:
            norm = normalize_indian_phone(digits)
        except ValueError:
            norm = f"+{digits}"
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT consent_granted, opt_out
                    FROM whatsapp_consent_records
                    WHERE phone = %s OR REGEXP_REPLACE(phone, '[^0-9]', '', 'g') = %s
                    LIMIT 1
                    """,
                    (norm, digits),
                )
                row = cur.fetchone()
                if row and row.get("opt_out"):
                    return False, "skipped_opted_out"
                if row and not row.get("consent_granted") and not consent_granted:
                    return False, "skipped_no_authoritative_consent"
        return True, "ok"

    def _record_outbox(
        self,
        *,
        idempotency_key: str,
        ia_number: Optional[str],
        masked_phone: str,
        template_name: str,
        body_params: list[str],
        status: str,
        local_message_id: Optional[str] = None,
        wamid: Optional[str] = None,
        last_error: Optional[str] = None,
        next_retry_at: Optional[datetime] = None,
    ) -> str:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO whatsapp_outbox (
                        idempotency_key, ia_number, masked_phone, template_name,
                        body_params, document_id, status, wamid, provider,
                        local_message_id, last_error, next_retry_at
                    )
                    VALUES (%s, %s, %s, %s, %s::jsonb, NULL, %s, %s, 'wati_v3', %s, %s, %s)
                    ON CONFLICT (idempotency_key) DO UPDATE
                        SET status = EXCLUDED.status,
                            wamid = COALESCE(EXCLUDED.wamid, whatsapp_outbox.wamid),
                            local_message_id = COALESCE(EXCLUDED.local_message_id, whatsapp_outbox.local_message_id),
                            provider = 'wati_v3',
                            last_error = EXCLUDED.last_error,
                            next_retry_at = EXCLUDED.next_retry_at,
                            retry_count = whatsapp_outbox.retry_count + 1,
                            updated_at = NOW()
                    RETURNING id
                    """,
                    (
                        idempotency_key,
                        ia_number,
                        masked_phone,
                        template_name,
                        json.dumps(body_params),
                        status,
                        wamid,
                        local_message_id,
                        last_error,
                        next_retry_at,
                    ),
                )
                return str(cur.fetchone()["id"])

    def _check_outbox_duplicate(self, idempotency_key: Optional[str]) -> Optional[dict[str, Any]]:
        if not idempotency_key:
            return None
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, status, wamid FROM whatsapp_outbox WHERE idempotency_key = %s LIMIT 1",
                    (idempotency_key,),
                )
                existing = cur.fetchone()
                if existing and existing["status"] in ("api_accepted", "delivered", "read", "sent", "needs_reconciliation"):
                    return {
                        "status": "duplicate_prevented",
                        "outbox_id": str(existing["id"]),
                        "message_id": existing.get("wamid"),
                    }
        return None

    def _pre_send_guard(
        self,
        *,
        to_phone: str,
        template_name: str,
        body_params: list[str],
        consent_granted: bool,
        ia_number: Optional[str],
        idem_key: str,
        local_message_id: str,
    ) -> Optional[dict[str, Any]]:
        from services.payment_first_sync_service import is_historical_phone, is_historical_student

        masked = mask_phone(to_phone)
        if (ia_number and is_historical_student(ia_number)) or is_historical_phone(to_phone):
            return {
                "status": "skipped_historical_student",
                "provider": "wati_v3",
                "mode": self.mode,
                "template_name": template_name,
            }

        dup = self._check_outbox_duplicate(idem_key)
        if dup:
            return {**dup, "provider": "wati_v3", "template_name": template_name}

        consent_ok, consent_reason = self.check_consent(to_phone, consent_granted)
        if not consent_ok:
            outbox_id = self._record_outbox(
                idempotency_key=idem_key,
                ia_number=ia_number,
                masked_phone=masked,
                template_name=template_name,
                body_params=body_params,
                status=consent_reason,
                local_message_id=local_message_id,
            )
            return {
                "status": consent_reason,
                "outbox_id": outbox_id,
                "provider": "wati_v3",
                "message_id": None,
                "template_name": template_name,
            }

        if self.mode == "mock":
            wamid = f"wamid.wati.mock.{template_name}.{_extract_digits(to_phone)[-4:] or '0000'}"
            outbox_id = self._record_outbox(
                idempotency_key=idem_key,
                ia_number=ia_number,
                masked_phone=masked,
                template_name=template_name,
                body_params=body_params,
                status="api_accepted",
                local_message_id=local_message_id,
                wamid=wamid,
            )
            return {
                "status": "api_accepted",
                "mode": "mock",
                "provider": "wati_v3",
                "outbox_id": outbox_id,
                "message_id": wamid,
                "local_message_id": local_message_id,
                "template_name": template_name,
            }

        if not self.settings.whatsapp_send_enabled:
            outbox_id = self._record_outbox(
                idempotency_key=idem_key,
                ia_number=ia_number,
                masked_phone=masked,
                template_name=template_name,
                body_params=body_params,
                status="skipped_send_disabled",
                local_message_id=local_message_id,
            )
            return {
                "status": "skipped_send_disabled",
                "mode": self.mode,
                "provider": "wati_v3",
                "outbox_id": outbox_id,
                "local_message_id": local_message_id,
                "template_name": template_name,
                "detail": "WHATSAPP_SEND_ENABLED is false; outbound WATI API calls are blocked.",
            }

        if self.mode != "live" and not self.is_recipient_allowed(to_phone):
            outbox_id = self._record_outbox(
                idempotency_key=idem_key,
                ia_number=ia_number,
                masked_phone=masked,
                template_name=template_name,
                body_params=body_params,
                status="blocked_not_allowlisted",
                local_message_id=local_message_id,
                last_error="Recipient not in authorized WATI sandbox test allowlist",
            )
            return {
                "status": "blocked_not_allowlisted",
                "mode": self.mode,
                "provider": "wati_v3",
                "outbox_id": outbox_id,
                "local_message_id": local_message_id,
                "template_name": template_name,
            }

        return None

    async def verify_connection(self) -> dict[str, Any]:
        """Read-only WATI API v3 connectivity check via GET /api/ext/v3/channels."""
        if self.mode == "mock":
            return {
                "ok": True,
                "provider": "wati_v3",
                "mode": "mock",
                "send_enabled": self.settings.whatsapp_send_enabled,
                "status": "Mock mode",
                "detail": "WATI API v3 adapter running safely in mock mode.",
            }
        if not (self.settings.wati_api_key or "").strip() or not (self.settings.wati_base_url or "").strip():
            return {
                "ok": False,
                "provider": "wati_v3",
                "mode": self.mode,
                "send_enabled": self.settings.whatsapp_send_enabled,
                "status": "Not configured",
                "detail": "WATI_BASE_URL and WATI_API_KEY are required.",
            }
        try:
            origin = self.base_url()
        except ValueError as exc:
            return {
                "ok": False,
                "provider": "wati_v3",
                "mode": self.mode,
                "send_enabled": self.settings.whatsapp_send_enabled,
                "status": "Invalid configuration",
                "detail": str(exc),
            }

        url = f"{origin}/api/ext/v3/channels?page_number=1&page_size=10"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, headers=self._auth_headers())
        if resp.status_code != 200:
            return {
                "ok": False,
                "provider": "wati_v3",
                "mode": self.mode,
                "send_enabled": self.settings.whatsapp_send_enabled,
                "status": "Connection failed",
                "detail": f"WATI API v3 HTTP {resp.status_code}",
            }
        data = resp.json() if resp.content else {}
        channels = data.get("channels") or []
        return {
            "ok": True,
            "provider": "wati_v3",
            "mode": self.mode,
            "send_enabled": self.settings.whatsapp_send_enabled,
            "status": "Connected (WATI Sandbox v3)" if self.mode == "sandbox" else "Connected (WATI v3)",
            "detail": {
                "channels_count": len(channels),
                "channel_types": sorted({str(c.get("channel") or "") for c in channels if isinstance(c, dict)}),
            },
        }

    async def list_webhook_event_types(self) -> list[str]:
        origin = self.base_url()
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{origin}/api/ext/v3/webhooks/event-types", headers=self._auth_headers())
            resp.raise_for_status()
            data = resp.json()
            return [str(x) for x in data] if isinstance(data, list) else []

    async def list_webhooks(self) -> list[dict[str, Any]]:
        origin = self.base_url()
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{origin}/api/ext/v3/webhooks", headers=self._auth_headers())
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else (data.get("webhooks") or data.get("items") or [])

    async def send_sandbox_text_message(
        self,
        *,
        to_phone: str,
        text: str,
        consent_granted: bool = True,
        ia_number: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Send a session text message through WATI API v3 (`POST /api/ext/v3/conversations/messages/text`).
        Uses `sandbox:<digits>` target in sandbox mode per WATI v3 documentation.
        """
        local_msg_id = idempotency_key or f"wati-txt-{uuid.uuid4().hex[:16]}"
        idem_key = idempotency_key or local_msg_id
        blocked = self._pre_send_guard(
            to_phone=to_phone,
            template_name="sandbox_session_text",
            body_params=[text[:200]],
            consent_granted=consent_granted,
            ia_number=ia_number,
            idem_key=idem_key,
            local_message_id=local_msg_id,
        )
        if blocked:
            return blocked

        digits = _extract_digits(to_phone)
        target = f"sandbox:{digits}" if self.mode == "sandbox" else digits
        origin = self.base_url()
        url = f"{origin}/api/ext/v3/conversations/messages/text"
        payload = {"target": target, "text": text}
        return await self._dispatch_v3_post(
            url=url,
            payload=payload,
            idem_key=idem_key,
            local_msg_id=local_msg_id,
            ia_number=ia_number,
            masked=mask_phone(to_phone),
            template_name="sandbox_session_text",
            body_params=[text[:200]],
        )

    async def send_template_message_v3(
        self,
        *,
        to_phone: str,
        template_name: str,
        custom_params: Optional[list[dict[str, str]]] = None,
        broadcast_name: Optional[str] = None,
        consent_granted: bool = True,
        ia_number: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        channel: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Send an approved WhatsApp template via WATI API v3 (`POST /api/ext/v3/messageTemplates/send`).
        Inspects HTTP status and recipient business result separately per WATI v3 guidelines.
        """
        local_msg_id = idempotency_key or f"wati-tpl-{uuid.uuid4().hex[:16]}"
        idem_key = idempotency_key or local_msg_id
        param_values = [str(p.get("value", "")) for p in (custom_params or [])]
        blocked = self._pre_send_guard(
            to_phone=to_phone,
            template_name=template_name,
            body_params=param_values,
            consent_granted=consent_granted,
            ia_number=ia_number,
            idem_key=idem_key,
            local_message_id=local_msg_id,
        )
        if blocked:
            return blocked

        digits = _extract_digits(to_phone)
        origin = self.base_url()
        url = f"{origin}/api/ext/v3/messageTemplates/send"
        recipient_obj: dict[str, Any] = {
            "target": digits,
            "local_message_id": local_msg_id,
        }
        if custom_params:
            recipient_obj["custom_params"] = custom_params

        payload: dict[str, Any] = {
            "template_name": template_name,
            "broadcast_name": broadcast_name or f"ia-{template_name}-{datetime.now(timezone.utc).strftime('%Y%m%d')}",
            "recipients": [recipient_obj],
        }
        selected_channel = (channel or self.settings.wati_sandbox_channel or "").strip()
        if selected_channel:
            payload["channel"] = selected_channel

        return await self._dispatch_v3_post(
            url=url,
            payload=payload,
            idem_key=idem_key,
            local_msg_id=local_msg_id,
            ia_number=ia_number,
            masked=mask_phone(to_phone),
            template_name=template_name,
            body_params=param_values,
        )

    async def _dispatch_v3_post(
        self,
        *,
        url: str,
        payload: dict[str, Any],
        idem_key: str,
        local_msg_id: str,
        ia_number: Optional[str],
        masked: str,
        template_name: str,
        body_params: list[str],
    ) -> dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=20.0) as client:
                    resp = await client.post(url, json=payload, headers=self._auth_headers())
                if resp.status_code >= 500 and attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue
                resp.raise_for_status()
                data = resp.json() if resp.content else {}
                ok_biz, wamid, biz_err = _parse_v3_send_outcome(data)
                if not ok_biz:
                    outbox_id = self._record_outbox(
                        idempotency_key=idem_key,
                        ia_number=ia_number,
                        masked_phone=masked,
                        template_name=template_name,
                        body_params=body_params,
                        status="failed",
                        local_message_id=local_msg_id,
                        wamid=wamid,
                        last_error=(biz_err or "WATI v3 business error")[:400],
                    )
                    return {
                        "status": "failed",
                        "mode": self.mode,
                        "provider": "wati_v3",
                        "outbox_id": outbox_id,
                        "local_message_id": local_msg_id,
                        "template_name": template_name,
                        "error": (biz_err or "WATI v3 business error")[:300],
                    }

                outbox_id = self._record_outbox(
                    idempotency_key=idem_key,
                    ia_number=ia_number,
                    masked_phone=masked,
                    template_name=template_name,
                    body_params=body_params,
                    status="api_accepted",
                    local_message_id=local_msg_id,
                    wamid=wamid,
                )
                return {
                    "status": "api_accepted",
                    "mode": self.mode,
                    "provider": "wati_v3",
                    "outbox_id": outbox_id,
                    "local_message_id": local_msg_id,
                    "message_id": wamid,
                    "template_name": template_name,
                }
            except httpx.TimeoutException as exc:
                # Uncertain request outcome must be reconciled, never blindly retried.
                reason = f"Uncertain WATI API v3 timeout; manual reconciliation required ({exc})"
                outbox_id = self._record_outbox(
                    idempotency_key=idem_key,
                    ia_number=ia_number,
                    masked_phone=masked,
                    template_name=template_name,
                    body_params=body_params,
                    status="needs_reconciliation",
                    local_message_id=local_msg_id,
                    last_error=reason[:400],
                    next_retry_at=None,
                )
                return {
                    "status": "needs_reconciliation",
                    "mode": self.mode,
                    "provider": "wati_v3",
                    "outbox_id": outbox_id,
                    "local_message_id": local_msg_id,
                    "template_name": template_name,
                    "error": reason[:300],
                }
            except (httpx.ConnectError, httpx.NetworkError, httpx.HTTPStatusError) as exc:
                last_exc = exc
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500:
                    err_detail = f"HTTP {exc.response.status_code}: {exc.response.text[:300]}"
                    outbox_id = self._record_outbox(
                        idempotency_key=idem_key,
                        ia_number=ia_number,
                        masked_phone=masked,
                        template_name=template_name,
                        body_params=body_params,
                        status="failed",
                        local_message_id=local_msg_id,
                        last_error=err_detail[:400],
                    )
                    return {
                        "status": "failed",
                        "mode": self.mode,
                        "provider": "wati_v3",
                        "outbox_id": outbox_id,
                        "local_message_id": local_msg_id,
                        "template_name": template_name,
                        "error": err_detail[:300],
                    }
                if attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue

        outbox_id = self._record_outbox(
            idempotency_key=idem_key,
            ia_number=ia_number,
            masked_phone=masked,
            template_name=template_name,
            body_params=body_params,
            status="failed",
            local_message_id=local_msg_id,
            last_error=str(last_exc)[:400],
            next_retry_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        return {
            "status": "failed",
            "mode": self.mode,
            "provider": "wati_v3",
            "outbox_id": outbox_id,
            "local_message_id": local_msg_id,
            "template_name": template_name,
            "error": str(last_exc)[:300],
        }


def _parse_v3_send_outcome(data: dict[str, Any]) -> tuple[bool, Optional[str], Optional[str]]:
    """
    Evaluate WATI v3 HTTP 200 JSON result separately from HTTP transport status.
    Handles both SendTextResponse (`{"message": {...}}`) and SendTemplateMessagesResponse
    (`{"success": bool, "error": ..., "recipients": [...]}`).
    """
    if "message" in data and isinstance(data["message"], dict):
        msg = data["message"]
        msg_id = msg.get("whatsappMessageId") or msg.get("id")
        return True, str(msg_id) if msg_id else None, None

    if data.get("success") is False:
        return False, None, str(data.get("error") or "WATI v3 request rejected")

    recips = data.get("recipients")
    if isinstance(recips, list):
        if not recips:
            return False, None, str(data.get("error") or "No recipients accepted by WATI v3")
        first = recips[0] if isinstance(recips[0], dict) else {}
        errs = first.get("errors") or []
        if errs:
            return False, None, json.dumps(errs)[:300]
        msg_id = first.get("whatsappMessageId") or first.get("messageId") or first.get("id")
        return True, str(msg_id) if msg_id else None, None

    msg_id = data.get("whatsappMessageId") or data.get("id")
    return True, str(msg_id) if msg_id else None, None
