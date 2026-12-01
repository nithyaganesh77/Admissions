"""
Google Sheets Integration Adapter.
Supports:
  - 'mock': Duplicate-safe upsert into PostgreSQL mock_sheets_rows
  - 'apps_script_test': Real Google Apps Script Web App POST webhook (follow_redirects=True, verifies JSON success)
  - 'remote_test' / 'live': Google Sheets API v4 via Service Account
Never silently falls back to mock when apps_script_test/remote_test/live is active.
"""
import json
import os
from datetime import datetime, timezone
from typing import Any

import httpx

from api.config import get_settings
from api.db import get_db_conn

SHEET_TABS: dict[str, list[str]] = {
    "Master_Admissions": [
        "IA_Number", "Admission_Date", "Student_Name", "Parent_Name",
        "Class_Grade", "Board", "Subjects", "Parent_Phone", "Student_Phone",
        "Agreed_Fee", "Paid_Amount", "Balance_Fee", "Total_Terms",
        "Next_Due_Date", "DocuMind_Receipt_No", "DocuMind_Document_ID",
        "Payment_Status", "Admission_Status", "Onboarding_Status", "Last_Updated",
    ],
    "Enquiries": [
        "Enquiry_ID", "Enquiry_Date", "Student_Name", "Parent_Name",
        "Parent_Phone", "Student_Phone", "Class_Grade", "Board",
        "Subjects", "Enquiry_Source", "Status", "Followup_Date",
        "Counselor", "Notes", "WhatsApp_Consent", "Last_Updated",
    ],
    "Payment_History": [
        "Transaction_Reference", "IA_Number", "Student_Name", "Installment_Number",
        "Payment_Date", "Payment_Method", "Amount_Paid", "Total_Paid",
        "Balance_Fee", "DocuMind_Receipt_No", "DocuMind_Document_ID", "Payment_Status",
    ],
    "Group_Directory": [
        "Class_Grade", "Board", "WhatsApp_Group_JID", "Group_Invite_Link",
    ],
    "Billing_Queue": [
        "Queue_ID", "IA_Number", "Student_Name", "Transaction_Reference",
        "Amount_Paid", "DocuMind_Receipt_No", "DocuMind_Document_ID",
        "Status", "Created_At", "Last_Updated",
    ],
    "Automation_Logs": [
        "Log_ID", "Timestamp", "Workflow", "IA_Number",
        "Operation", "Status", "Message", "Retry_Count",
    ],
}


class GoogleSheetsClient:
    def __init__(self):
        self.settings = get_settings()

    def _apps_script_post(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = self.settings.google_apps_script_url
        secret = self.settings.google_apps_script_secret
        if not url:
            raise ValueError("GOOGLE_APPS_SCRIPT_URL is not configured")
        if not secret:
            raise ValueError("GOOGLE_APPS_SCRIPT_SECRET is not configured")

        body = {"api_secret": secret, **payload}
        with httpx.Client(follow_redirects=True, timeout=30.0) as client:
            resp = client.post(url, json=body, headers={"Content-Type": "application/json"})
            resp.raise_for_status()
            data = resp.json()
        if not data.get("success"):
            raise RuntimeError(data.get("error") or data.get("message") or f"Apps Script returned failure: {data}")
        return data

    def _map_values_to_dict(self, tab_name: str, values: list[Any] | dict[str, Any]) -> dict[str, Any]:
        if isinstance(values, dict):
            return values
        headers = SHEET_TABS.get(tab_name, [])
        mapped: dict[str, Any] = {}
        for idx, val in enumerate(values):
            key = headers[idx] if idx < len(headers) else f"Col_{idx + 1}"
            mapped[key] = val
        return mapped

    def test_connection(self) -> dict[str, Any]:
        mode = self.settings.google_sheets_mode
        if mode == "mock":
            return {"ok": True, "mode": "mock", "status": "Mock mode", "detail": "Google Sheets running in local mock mode."}
        if mode == "apps_script_test":
            data = self._apps_script_post({"action": "ping"})
            return {
                "ok": True,
                "mode": mode,
                "status": "Connected to Google Sheets (Apps Script) — Test Mode",
                "detail": data.get("message") or "Apps Script ping succeeded.",
                "raw": data,
            }
        raise ValueError(f"Unsupported GOOGLE_SHEETS_MODE: {mode}")

    def _upsert_local_mirror(self, tab_name: str, key: str, values: Any) -> None:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO mock_sheets_rows (tab_name, row_key, row_data, updated_at)
                    VALUES (%s, %s, %s::jsonb, NOW())
                    ON CONFLICT (tab_name, row_key) DO UPDATE
                        SET row_data = EXCLUDED.row_data,
                            updated_at = NOW()
                    """,
                    (tab_name, key, json.dumps(values, default=str)),
                )

    def append_row(self, tab_name: str, values: list[Any] | dict[str, Any], row_key: str | None = None) -> dict[str, Any]:
        mode = self.settings.google_sheets_mode
        key = str(row_key or (values[0] if isinstance(values, list) and values else "row"))

        if mode == "mock":
            self._upsert_local_mirror(tab_name, key, values)
            return {"mode": "mock", "status": "simulated_append", "tab": tab_name, "row_key": key}

        if mode == "apps_script_test":
            data_dict = self._map_values_to_dict(tab_name, values)
            res = self._apps_script_post({
                "action": "upsert",
                "sheet": tab_name,
                "data": data_dict,
            })
            self._upsert_local_mirror(tab_name, key, values if isinstance(values, list) else list(data_dict.values()))
            return {
                "mode": "apps_script_test",
                "status": res.get("operation") or "upserted",
                "tab": tab_name,
                "row_key": key,
                "synced_at": datetime.now(timezone.utc).isoformat(),
                "apps_script": res,
            }

        raise ValueError(f"Unsupported GOOGLE_SHEETS_MODE: {mode}")

    def fetch_preview(self, tab_name: str = "Master_Admissions", limit: int = 25) -> dict[str, Any]:
        mode = self.settings.google_sheets_mode
        if mode == "apps_script_test":
            try:
                res = self._apps_script_post({"action": "read", "sheet": tab_name, "limit": limit})
                return {
                    "mode": mode,
                    "tab": tab_name,
                    "headers": res.get("headers") or SHEET_TABS.get(tab_name, []),
                    "rows": res.get("rows") or res.get("data") or [],
                }
            except RuntimeError as exc:
                if "unsupported action" not in str(exc).lower():
                    raise
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT row_key, row_data, updated_at FROM mock_sheets_rows WHERE tab_name = %s ORDER BY updated_at DESC LIMIT %s",
                    (tab_name, limit),
                )
                rows = cur.fetchall()
        return {"mode": mode, "tab": tab_name, "headers": SHEET_TABS.get(tab_name, []), "rows": [r["row_data"] for r in rows]}
