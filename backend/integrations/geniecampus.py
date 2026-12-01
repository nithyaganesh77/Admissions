"""
GenieCampus Read-Only Integration Adapter.

Strictly downstream and read-only:
- Authoritative source: GenieCampus (students, enquiries, IA numbers, payments, activation).
- Modes:
  - 'mock' (default): Returns safe simulated data using PR #22 schemas; no external calls.
  - 'remote_readonly': Authorized read-only GET lookups via /api/integration/v1/* with X-Integration-Key.
- All outbound write operations (POST/PATCH/PUT/DELETE) to GenieCampus are strictly disabled
  and blocked at the backend adapter level.
- Note on API credentials: The draft PR #22 OpenAPI specification defines a single
  X-Integration-Key without a separate read-only scope; read-only enforcement is therefore
  guaranteed by this adapter until the GenieCampus team provisions a scoped read-only key.
"""
from __future__ import annotations

from typing import Any, Optional
import httpx

from api.config import get_settings


class GenieCampusReadOnlyError(PermissionError):
    """Raised when any outbound write operation to GenieCampus is attempted."""


class GenieCampusClient:
    READ_ONLY_CAPABILITY_NOTE = (
        "Revised PR #22 OpenAPI spec defines IntegrationReadOnlyKey (N8N_READONLY_API_KEY) with GET-only "
        "middleware (HTTP 405 on writes). Keep GENIECAMPUS_MODE=mock until TEST deployment & credentials are confirmed."
    )

    def __init__(self) -> None:
        self.settings = get_settings()

    @property
    def mode(self) -> str:
        return self.settings.geniecampus_mode

    @property
    def is_read_only_enforced(self) -> bool:
        return True

    def _headers(self) -> dict[str, str]:
        api_key = self.settings.geniecampus_readonly_api_key or self.settings.geniecampus_api_key
        return {
            "X-Integration-Key": api_key,
            "Accept": "application/json",
        }

    async def _get(self, path: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if self.mode == "mock":
            raise RuntimeError("_get should not be called in mock mode")
        if self.mode != "remote_readonly":
            raise GenieCampusReadOnlyError(
                f"Unsupported GENIECAMPUS_MODE='{self.mode}'. Only 'mock' and 'remote_readonly' are permitted."
            )
        base_url = self.settings.geniecampus_test_api_base_url or self.settings.geniecampus_base_url
        api_key = self.settings.geniecampus_readonly_api_key or self.settings.geniecampus_api_key
        if not base_url or not api_key:
            raise ValueError("GENIECAMPUS_TEST_API_BASE_URL and GENIECAMPUS_READONLY_API_KEY are required for remote_readonly mode.")

        url = f"{base_url.rstrip('/')}{path}"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, params=params, headers=self._headers())
            resp.raise_for_status()
            return resp.json()

    async def verify_connection(self) -> dict[str, Any]:
        if self.mode == "mock":
            return {
                "ok": True,
                "mode": "mock",
                "read_only": True,
                "status": "Mock mode (Read-Only)",
                "detail": "GenieCampus connection is in safe mock mode until TEST deployment (PR #22) is confirmed ready.",
                "capability_note": self.READ_ONLY_CAPABILITY_NOTE,
            }
        data = await self._get("/api/integration/v1/health")
        return {
            "ok": True,
            "mode": self.mode,
            "read_only": True,
            "status": "Connected (Read-Only)",
            "detail": data,
            "capability_note": self.READ_ONLY_CAPABILITY_NOTE,
        }

    async def lookup_student(
        self,
        student_id: Optional[str] = None,
        mobile: Optional[str] = None,
    ) -> dict[str, Any]:
        if not student_id and not mobile:
            raise ValueError("Either student_id or mobile must be provided")

        if self.mode == "mock":
            ia = student_id or "IA123"
            return {
                "mode": "mock",
                "read_only": True,
                "student": {
                    "student_id": ia,
                    "name": "Sample Student",
                    "student_mobile": mobile or "9000000003",
                    "class": "12",
                    "board": "CBSE",
                    "subjects": ["Maths", "Physics"],
                    "parent_name": "Sample Parent",
                    "parent_mobile": "9000000001",
                    "total_agreed_fee": 50000,
                    "paid_amount": 10000,
                    "balance_amount": 40000,
                    "next_due": "2027-01-10",
                },
            }

        params = {"student_id": student_id} if student_id else {"mobile": mobile}
        return await self._get("/api/integration/v1/students", params=params)

    async def lookup_enquiry(
        self,
        enquiry_id: Optional[str] = None,
        q: Optional[str] = None,
        status: Optional[str] = None,
        mobile: Optional[str] = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        if self.mode == "mock":
            return {
                "mode": "mock",
                "read_only": True,
                "enquiry": {
                    "id": 123,
                    "enq_id": enquiry_id or "ENQ-123",
                    "student_name": "Sample Student",
                    "mobile_number": mobile or "9000000001",
                    "class_board": "Class 12 - CBSE",
                    "status": status or "Pending",
                },
            }

        if enquiry_id:
            return await self._get(f"/api/integration/v1/enquiries/{enquiry_id}")
        params = {k: v for k, v in {"q": q, "status": status, "mobile": mobile, "limit": limit}.items() if v is not None}
        return await self._get("/api/integration/v1/enquiries", params=params)

    async def lookup_fee_summary(self, student_id: str) -> dict[str, Any]:
        if self.mode == "mock":
            return {
                "mode": "mock",
                "read_only": True,
                "student_id": student_id,
                "fee": {
                    "total_agreed_fee": 50000,
                    "paid_amount": 10000,
                    "balance_amount": 40000,
                    "next_due": "2027-01-10",
                },
            }
        return await self._get(f"/api/integration/v1/students/{student_id}/fees")

    async def lookup_activation_status(self, student_id: str) -> dict[str, Any]:
        if self.mode == "mock":
            return {
                "mode": "mock",
                "read_only": True,
                "student_id": student_id,
                "account_status": "requires_password_reset",
                "note": "Derived from must_reset_password; do not infer full activation without confirmation.",
            }
        return await self._get(f"/api/integration/v1/students/{student_id}/activation-status")

    async def lookup_payment_history(self, student_id: str) -> dict[str, Any]:
        if self.mode == "mock":
            return {
                "mode": "mock",
                "read_only": True,
                "student_id": student_id,
                "payments": [
                    {
                        "payment_id": "gateway-unique-transaction-id",
                        "amount": 10000,
                        "installment_number": 1,
                        "paid_at": "2026-12-01T12:00:00.000Z",
                        "payment_method": "UPI",
                        "reference": "gateway-order-id",
                    }
                ],
            }
        return await self._get(f"/api/integration/v1/students/{student_id}/payments")

    # --- Strictly Disabled Outbound Write Methods ---
    async def upsert_enquiry(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.mode != "mock":
            raise GenieCampusReadOnlyError(
                "Outbound write blocked: Intellekt Academy is strictly read-only toward GenieCampus."
            )
        return {
            "mode": "mock",
            "read_only": True,
            "status": "skipped_read_only",
            "detail": "GenieCampus is authoritative; outbound enquiry writes are disabled.",
        }

    async def update_student_profile(self, ia_number: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self.mode != "mock":
            raise GenieCampusReadOnlyError(
                "Outbound write blocked: Intellekt Academy cannot modify GenieCampus student records."
            )
        return {
            "mode": "mock",
            "read_only": True,
            "status": "skipped_read_only",
            "ia_number": ia_number,
            "detail": "GenieCampus is authoritative; outbound student updates are disabled.",
        }
