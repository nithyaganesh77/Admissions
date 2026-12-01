"""
WhatsApp Business Cloud API Adapter (Official Meta Graph API).
- Enforces messaging consent before sending non-transactional or onboarding messages.
- Uses approved templates and group invite links (official Cloud API does not allow
  force-adding users to groups).
- Unofficial Evolution API / WAHA is disabled by default (ENABLE_UNOFFICIAL_WA=false).
"""
import httpx
from api.config import get_settings


class WhatsAppClient:
    def __init__(self):
        self.settings = get_settings()

    async def send_template_message(
        self,
        to_phone: str,
        template_name: str,
        body_params: list[str],
        consent_granted: bool = True,
        document_url: str | None = None,
        document_filename: str | None = None,
    ) -> dict:
        if not consent_granted:
            return {
                "status": "skipped_no_consent",
                "provider": "cloud_api",
                "message_id": None,
                "template_name": template_name,
            }

        wa_phone = to_phone.lstrip("+")

        if self.settings.whatsapp_mode == "mock":
            return {
                "status": "sent",
                "mode": "mock",
                "provider": "cloud_api",
                "message_id": f"wamid.mock.{template_name}.{wa_phone[-4:]}",
                "template_name": template_name,
                "params": body_params,
                "document_url": document_url,
            }

        url = (
            f"https://graph.facebook.com/{self.settings.whatsapp_api_version}"
            f"/{self.settings.whatsapp_phone_number_id}/messages"
        )
        components = []
        if document_url:
            components.append({
                "type": "header",
                "parameters": [{
                    "type": "document",
                    "document": {
                        "link": document_url,
                        "filename": document_filename or "document.pdf",
                    },
                }],
            })
        if body_params:
            components.append({
                "type": "body",
                "parameters": [{"type": "text", "text": str(p)} for p in body_params],
            })

        payload = {
            "messaging_product": "whatsapp",
            "to": wa_phone,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": "en"},
                "components": components,
            },
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {self.settings.whatsapp_access_token}"},
            )
            resp.raise_for_status()
            data = resp.json()
            msg_id = (data.get("messages") or [{}])[0].get("id")
            return {
                "status": "sent",
                "mode": "live",
                "provider": "cloud_api",
                "message_id": msg_id,
                "template_name": template_name,
            }
