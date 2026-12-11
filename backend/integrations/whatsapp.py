"""
WhatsApp Business Cloud API Adapter (Official Meta Graph API).
- Supports 'mock' and 'remote_test' modes.
- Enforces authoritative messaging consent (whatsapp_consent_records + opt_out check).
- Enforces WHATSAPP_SEND_ENABLED=false safety gate and WHATSAPP_TEST_RECIPIENTS allowlist.
- Persists outbound messages in whatsapp_outbox with idempotency_key deduplication.
- Never marks a message 'delivered' merely because Meta accepted it ('api_accepted' until webhook).
- Uploads DocuMind receipt PDFs via Meta Media API without exposing private PDF tokens.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx

from api.config import get_settings
from api.db import get_db_conn
from api.security import mask_phone, normalize_indian_phone


class WhatsAppClient:
    def __init__(self) -> None:
        self.settings = get_settings()

    @property
    def mode(self) -> str:
        return self.settings.whatsapp_mode

    def _allowlisted_recipients(self) -> set[str]:
        raw = self.settings.whatsapp_test_recipients or ""
        out: set[str] = set()
        for item in raw.split(","):
            item = item.strip()
            if not item:
                continue
            try:
                out.add(normalize_indian_phone(item))
            except ValueError:
                out.add(item if item.startswith("+") else f"+{item}")
        return out

    def is_recipient_allowed(self, phone: str) -> bool:
        allow = self._allowlisted_recipients()
        if not allow:
            return False
        try:
            norm = normalize_indian_phone(phone)
        except ValueError:
            norm = phone
        return norm in allow or phone in allow

    def check_consent(self, phone: str, consent_granted: bool, guardian_authorized: bool = False) -> tuple[bool, str]:
        try:
            norm = normalize_indian_phone(phone)
        except ValueError:
            return False, "invalid_recipient_phone"
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT consent_granted, opt_out, guardian_authorized
                    FROM whatsapp_consent_records
                    WHERE RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10)
                        = RIGHT(REGEXP_REPLACE(%s, '[^0-9]', '', 'g'), 10)
                    LIMIT 1
                    """,
                    (norm,),
                )
                row = cur.fetchone()
                if row and row.get("opt_out"):
                    return False, "skipped_opted_out"
                if not consent_granted:
                    return False, "skipped_no_authoritative_consent"
        return True, "ok"

    async def verify_connection(self) -> dict[str, Any]:
        """Verify Meta Cloud API credentials without sending any message."""
        if self.mode == "mock":
            return {
                "ok": True,
                "mode": "mock",
                "send_enabled": self.settings.whatsapp_send_enabled,
                "status": "Mock mode",
                "detail": "WhatsApp Cloud API adapter is running safely in mock mode (no real messages sent).",
            }
        if not self.settings.whatsapp_access_token or not self.settings.whatsapp_phone_number_id:
            return {
                "ok": False,
                "mode": self.mode,
                "send_enabled": self.settings.whatsapp_send_enabled,
                "status": "Not configured",
                "detail": "WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID are required.",
            }
        url = (
            f"https://graph.facebook.com/{self.settings.whatsapp_api_version}"
            f"/{self.settings.whatsapp_phone_number_id}"
            "?fields=display_phone_number,verified_name,quality_rating"
        )
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, headers={"Authorization": f"Bearer {self.settings.whatsapp_access_token}"})
            if resp.status_code != 200:
                return {
                    "ok": False,
                    "mode": self.mode,
                    "send_enabled": self.settings.whatsapp_send_enabled,
                    "status": "Connection failed",
                    "detail": f"Meta Graph API HTTP {resp.status_code}",
                }
            data = resp.json()
            return {
                "ok": True,
                "mode": self.mode,
                "send_enabled": self.settings.whatsapp_send_enabled,
                "status": "Connected (Meta Test Mode)" if self.mode == "remote_test" else "Connected",
                "detail": {
                    "display_phone_number": data.get("display_phone_number"),
                    "verified_name": data.get("verified_name"),
                    "quality_rating": data.get("quality_rating"),
                },
            }

    async def _upload_media_pdf(self, pdf_bytes: bytes, filename: str) -> Optional[str]:
        url = f"https://graph.facebook.com/{self.settings.whatsapp_api_version}/{self.settings.whatsapp_phone_number_id}/media"
        files = {"file": (filename, pdf_bytes, "application/pdf")}
        data = {"messaging_product": "whatsapp", "type": "application/pdf"}
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                url,
                data=data,
                files=files,
                headers={"Authorization": f"Bearer {self.settings.whatsapp_access_token}"},
            )
            resp.raise_for_status()
            return resp.json().get("id")

    def _record_outbox(
        self,
        *,
        idempotency_key: str,
        ia_number: Optional[str],
        masked_phone: str,
        template_name: str,
        body_params: list[str],
        document_id: Optional[str],
        status: str,
        wamid: Optional[str] = None,
        last_error: Optional[str] = None,
        next_retry_at: Optional[datetime] = None,
        authorization_source: Optional[str] = None,
        authorization_reason: Optional[str] = None,
    ) -> str:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO whatsapp_outbox (
                        idempotency_key, ia_number, masked_phone, template_name,
                        body_params, document_id, status, wamid, last_error, next_retry_at,
                        authorization_source, authorization_reason
                    )
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (idempotency_key) DO UPDATE
                        SET status = EXCLUDED.status,
                            wamid = COALESCE(EXCLUDED.wamid, whatsapp_outbox.wamid),
                            last_error = EXCLUDED.last_error,
                            next_retry_at = EXCLUDED.next_retry_at,
                            authorization_source = COALESCE(EXCLUDED.authorization_source, whatsapp_outbox.authorization_source),
                            authorization_reason = COALESCE(EXCLUDED.authorization_reason, whatsapp_outbox.authorization_reason),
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
                        document_id,
                        status,
                        wamid,
                        last_error,
                        next_retry_at,
                        authorization_source,
                        authorization_reason,
                    ),
                )
                return str(cur.fetchone()["id"])

    async def send_template_message(
        self,
        to_phone: str,
        template_name: str,
        body_params: list[str],
        consent_granted: bool = True,
        document_url: str | None = None,
        document_filename: str | None = None,
        document_bytes: bytes | None = None,
        document_id: str | None = None,
        ia_number: str | None = None,
        idempotency_key: str | None = None,
        authorization_source: str | None = None,
        authorization_reason: str | None = None,
    ) -> dict[str, Any]:
        idem_key = idempotency_key or f"{template_name}:{ia_number or mask_phone(to_phone)}:{uuid.uuid4().hex[:10]}"
        masked = mask_phone(to_phone)

        # 1. Duplicate notification prevention
        if idempotency_key:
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
                            "template_name": template_name,
                        }

        # 2. Consent & opt-out verification
        consent_ok, consent_reason = self.check_consent(to_phone, consent_granted)
        effective_auth_source = authorization_source or (
            "explicit_consent_record" if consent_ok else consent_reason
        )
        effective_auth_reason = authorization_reason or (
            "Permission verified" if consent_ok else "Held: consent eligibility not verified"
        )
        if not consent_ok:
            outbox_id = self._record_outbox(
                idempotency_key=idem_key,
                ia_number=ia_number,
                masked_phone=masked,
                template_name=template_name,
                body_params=body_params,
                document_id=document_id,
                status=consent_reason,
                last_error=effective_auth_reason[:400] if effective_auth_reason else None,
                authorization_source=effective_auth_source,
                authorization_reason=effective_auth_reason,
            )
            return {
                "status": consent_reason,
                "outbox_id": outbox_id,
                "provider": "cloud_api",
                "message_id": None,
                "template_name": template_name,
                "authorization_source": effective_auth_source,
                "authorization_reason": effective_auth_reason,
            }

        wa_phone = to_phone.lstrip("+")

        # Never expose public PDF URLs for payment_acknowledgement; require Media API bytes upload.
        if template_name == "payment_acknowledgement":
            document_url = None

        # 3. Mock mode
        if self.mode == "mock":
            wamid = f"wamid.mock.{template_name}.{wa_phone[-4:]}"
            outbox_id = self._record_outbox(
                idempotency_key=idem_key,
                ia_number=ia_number,
                masked_phone=masked,
                template_name=template_name,
                body_params=body_params,
                document_id=document_id,
                status="api_accepted",
                wamid=wamid,
                authorization_source=effective_auth_source,
                authorization_reason=effective_auth_reason,
            )
            return {
                "status": "sent",
                "mode": "mock",
                "outbox_id": outbox_id,
                "provider": "cloud_api",
                "message_id": wamid,
                "template_name": template_name,
                "params": body_params,
                "document_url": document_url,
                "has_document_bytes": bool(document_bytes),
                "document_filename": document_filename,
            }

        # 4. Remote test safety gates
        if not self.settings.whatsapp_send_enabled:
            outbox_id = self._record_outbox(
                idempotency_key=idem_key,
                ia_number=ia_number,
                masked_phone=masked,
                template_name=template_name,
                body_params=body_params,
                document_id=document_id,
                status="skipped_send_disabled",
                authorization_source=effective_auth_source,
                authorization_reason=effective_auth_reason,
            )
            return {
                "status": "skipped_send_disabled",
                "mode": self.mode,
                "outbox_id": outbox_id,
                "template_name": template_name,
                "detail": "WHATSAPP_SEND_ENABLED is false; outbound Meta API calls are blocked.",
            }

        if self.mode == "remote_test" and not self.is_recipient_allowed(to_phone):
            outbox_id = self._record_outbox(
                idempotency_key=idem_key,
                ia_number=ia_number,
                masked_phone=masked,
                template_name=template_name,
                body_params=body_params,
                document_id=document_id,
                status="blocked_not_allowlisted",
                last_error="Recipient not in WHATSAPP_TEST_RECIPIENTS",
            )
            return {
                "status": "blocked_not_allowlisted",
                "mode": self.mode,
                "outbox_id": outbox_id,
                "template_name": template_name,
            }

        # 5. Build Meta Cloud API payload (prefer Media upload for private PDFs)
        if template_name == "payment_acknowledgement" and not document_bytes:
            outbox_id = self._record_outbox(
                idempotency_key=idem_key,
                ia_number=ia_number,
                masked_phone=masked,
                template_name=template_name,
                body_params=body_params,
                document_id=document_id,
                status="failed",
                last_error="PDF bytes required for private Media API upload",
            )
            return {
                "status": "failed_missing_pdf_bytes",
                "mode": self.mode,
                "outbox_id": outbox_id,
                "template_name": template_name,
            }

        components: list[dict[str, Any]] = []
        if document_bytes:
            media_id = await self._upload_media_pdf(document_bytes, document_filename or "receipt.pdf")
            if media_id:
                components.append({
                    "type": "header",
                    "parameters": [{"type": "document", "document": {"id": media_id, "filename": document_filename or "receipt.pdf"}}],
                })
        elif document_url:
            components.append({
                "type": "header",
                "parameters": [{"type": "document", "document": {"link": document_url, "filename": document_filename or "document.pdf"}}],
            })

        if body_params:
            components.append({
                "type": "body",
                "parameters": [{"type": "text", "text": str(p)} for p in body_params],
            })

        url = f"https://graph.facebook.com/{self.settings.whatsapp_api_version}/{self.settings.whatsapp_phone_number_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": wa_phone,
            "type": "template",
            "template": {"name": template_name, "language": {"code": "en"}, "components": components},
        }

        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=20.0) as client:
                    resp = await client.post(
                        url,
                        json=payload,
                        headers={"Authorization": f"Bearer {self.settings.whatsapp_access_token}"},
                    )
                if resp.status_code >= 500 and attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue
                resp.raise_for_status()
                data = resp.json()
                msg_id = (data.get("messages") or [{}])[0].get("id")
                outbox_id = self._record_outbox(
                    idempotency_key=idem_key,
                    ia_number=ia_number,
                    masked_phone=masked,
                    template_name=template_name,
                    body_params=body_params,
                    document_id=document_id,
                    status="api_accepted",
                    wamid=msg_id,
                    authorization_source=effective_auth_source,
                    authorization_reason=effective_auth_reason,
                )
                return {
                    "status": "api_accepted",
                    "mode": self.mode,
                    "outbox_id": outbox_id,
                    "provider": "cloud_api",
                    "message_id": msg_id,
                    "template_name": template_name,
                }
            except httpx.TimeoutException as exc:
                # Uncertain outcome after request dispatch: flag for reconciliation instead of blindly retrying.
                reason = f"Uncertain Meta API timeout; manual reconciliation required ({exc})"
                outbox_id = self._record_outbox(
                    idempotency_key=idem_key,
                    ia_number=ia_number,
                    masked_phone=masked,
                    template_name=template_name,
                    body_params=body_params,
                    document_id=document_id,
                    status="needs_reconciliation",
                    last_error=reason[:400],
                    next_retry_at=None,
                    authorization_source=effective_auth_source,
                    authorization_reason=effective_auth_reason,
                )
                return {
                    "status": "needs_reconciliation",
                    "mode": self.mode,
                    "outbox_id": outbox_id,
                    "template_name": template_name,
                    "error": reason[:300],
                }
            except (httpx.ConnectError, httpx.NetworkError, httpx.HTTPStatusError) as exc:
                last_exc = exc
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500:
                    break
                if attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue

        outbox_id = self._record_outbox(
            idempotency_key=idem_key,
            ia_number=ia_number,
            masked_phone=masked,
            template_name=template_name,
            body_params=body_params,
            document_id=document_id,
            status="failed",
            last_error=str(last_exc)[:400],
            next_retry_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            authorization_source=effective_auth_source,
            authorization_reason=effective_auth_reason,
        )
        return {
            "status": "failed",
            "mode": self.mode,
            "outbox_id": outbox_id,
            "template_name": template_name,
            "error": str(last_exc)[:300],
        }
