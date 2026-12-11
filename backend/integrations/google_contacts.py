"""
Google Contacts / Google People API Adapter.
- Normalizes phone numbers with country code (+91).
- Checks if a contact already exists before saving to prevent duplicates.
- Supports 'mock' (default local dedup table) and 'google_people_api' (People API v1).
- Never uses unofficial WhatsApp browser automation.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
from typing import Any
import httpx

from api.config import get_settings
from api.db import get_db_conn
from api.security import mask_phone, normalize_indian_phone, sanitize_text


_REVOKED_TOKEN_FINGERPRINTS: set[str] = set()


class GoogleContactsAuthRevokedError(RuntimeError):
    """Raised when Google OAuth authorization has been revoked or is permanently invalid."""


def _token_fingerprint(refresh_token: str) -> str:
    return hashlib.sha256(refresh_token.encode("utf-8")).hexdigest()[:16]


def _short_year(val: str | None) -> str:
    digits = "".join(ch for ch in str(val or "").strip() if ch.isdigit())
    if len(digits) >= 4:
        return digits[-2:]
    if len(digits) == 2:
        return digits
    return ""


def _derive_subject_code(subjects: str | list[str] | tuple[str, ...] | None) -> str:
    if not subjects:
        return ""
    if isinstance(subjects, (list, tuple)):
        subj_text = " ".join(str(s) for s in subjects if s)
    else:
        subj_text = str(subjects)
    lowered = sanitize_text(subj_text).lower()
    if re.search(r"\bboth\b", lowered):
        return "B"
    has_physics = bool(re.search(r"\bphysics\b", lowered))
    has_maths = bool(re.search(r"\b(math|maths|mathematics)\b", lowered))
    if has_physics and has_maths:
        return "B"
    if has_physics:
        return "P"
    if has_maths:
        return "M"
    return ""


def format_google_contact_name(
    student_name: str | None,
    *,
    class_board: str | None = None,
    board: str | None = None,
    class_grade: str | None = None,
    subjects: str | list[str] | tuple[str, ...] | None = None,
    academic_year_from: str | None = None,
    academic_year_to: str | None = None,
    batch: str | None = None,
) -> str:
    """
    Format Google Contact display name as: StudentName Board ClassSubject Batch
    Examples: 'Arjun CBSE 10P 26-27', 'Arjun CBSE 10M 26-27', 'Arjun CBSE 10B 26-27'.
    """
    clean_student = sanitize_text(student_name) or "Intellekt Enquiry"

    resolved_board = sanitize_text(board)
    resolved_class = sanitize_text(class_grade)
    if class_board and (not resolved_board or not resolved_class):
        cb_text = sanitize_text(class_board)
        if "-" in cb_text:
            left, right = [part.strip() for part in cb_text.split("-", 1)]
            # Detect whether left or right is the class vs board
            if any(ch.isdigit() for ch in left) and not any(ch.isdigit() for ch in right):
                resolved_class = resolved_class or left
                resolved_board = resolved_board or right
            else:
                resolved_board = resolved_board or left
                resolved_class = resolved_class or right
        else:
            for tok in cb_text.split():
                if tok.lower() == "class":
                    continue
                if any(ch.isdigit() for ch in tok) and not resolved_class:
                    resolved_class = tok
                elif not resolved_board:
                    resolved_board = tok

    if resolved_class.lower().startswith("class "):
        resolved_class = resolved_class[6:].strip()

    subject_code = _derive_subject_code(subjects)
    class_with_subject = f"{resolved_class}{subject_code}" if resolved_class else ""

    y_from = _short_year(academic_year_from)
    y_to = _short_year(academic_year_to)
    resolved_batch = ""
    if y_from and y_to:
        resolved_batch = f"{y_from}-{y_to}"
    elif batch:
        b_clean = sanitize_text(batch)
        # Only accept year-range batch labels (e.g. '26-27' or '2026-2027'); ignore descriptive labels like 'Regular Batch'
        m_yr = re.match(r"^(?:20)?(\d{2})\s*[-/]\s*(?:20)?(\d{2})$", b_clean)
        if m_yr:
            resolved_batch = f"{m_yr.group(1)}-{m_yr.group(2)}"
    if not resolved_batch:
        default_b = sanitize_text(get_settings().default_academic_batch or "")
        m_def = re.match(r"^(?:20)?(\d{2})\s*[-/]\s*(?:20)?(\d{2})$", default_b)
        resolved_batch = f"{m_def.group(1)}-{m_def.group(2)}" if m_def else default_b

    # Normalize Stateboard/State Board cleanly for readable contact display names
    if resolved_board.lower() in {"stateboard", "state_board", "tn_state", "tn state", "tamil nadu state board"}:
        resolved_board = "State Board"

    parts = [p for p in (clean_student, resolved_board, class_with_subject, resolved_batch) if p]
    return " ".join(parts)


def _is_transient_http_error(exc: Exception) -> bool:
    if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {429, 500, 502, 503, 504}
    return False


def _is_revoked_oauth_response(resp: httpx.Response) -> bool:
    if resp.status_code in {400, 401, 403}:
        try:
            body = resp.json()
            err = str(body.get("error", "")).lower()
            if err in {"invalid_grant", "invalid_client", "unauthorized_client"}:
                return True
        except Exception:
            pass
    return resp.status_code in {401, 403}


class GoogleContactsClient:
    def __init__(self) -> None:
        self.settings = get_settings()

    @property
    def mode(self) -> str:
        return self.settings.google_contacts_mode

    async def _request_with_retry(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        max_attempts: int = 3,
        **kwargs: Any,
    ) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                resp = await client.request(method, url, **kwargs)
                if _is_revoked_oauth_response(resp):
                    raise GoogleContactsAuthRevokedError(
                        f"Google Contacts authorization revoked or invalid (HTTP {resp.status_code}); retries halted."
                    )
                resp.raise_for_status()
                return resp
            except GoogleContactsAuthRevokedError:
                raise
            except Exception as exc:
                last_exc = exc
                if attempt < max_attempts and _is_transient_http_error(exc):
                    await asyncio.sleep(0.5 * attempt)
                    continue
                raise
        raise last_exc or RuntimeError("Google Contacts request failed")

    async def _get_access_token(self) -> str:
        if self.settings.google_contacts_token:
            return self.settings.google_contacts_token
        if (
            self.settings.google_contacts_client_id
            and self.settings.google_contacts_client_secret
            and self.settings.google_contacts_refresh_token
        ):
            fp = _token_fingerprint(self.settings.google_contacts_refresh_token)
            if fp in _REVOKED_TOKEN_FINGERPRINTS:
                raise GoogleContactsAuthRevokedError(
                    "Google Contacts refresh token is marked revoked; skipping retry until re-authorized."
                )
            async with httpx.AsyncClient(timeout=15.0) as client:
                try:
                    r = await self._request_with_retry(
                        client,
                        "POST",
                        "https://oauth2.googleapis.com/token",
                        data={
                            "client_id": self.settings.google_contacts_client_id,
                            "client_secret": self.settings.google_contacts_client_secret,
                            "refresh_token": self.settings.google_contacts_refresh_token,
                            "grant_type": "refresh_token",
                        },
                    )
                    return r.json()["access_token"]
                except GoogleContactsAuthRevokedError:
                    _REVOKED_TOKEN_FINGERPRINTS.add(fp)
                    raise
        raise RuntimeError(
            "GOOGLE_CONTACTS_TOKEN or OAuth refresh credentials (CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN) required."
        )

    async def sync_contact(self, name: str, raw_phone: str, enquiry_id: str | None = None) -> dict[str, Any]:
        norm_phone = normalize_indian_phone(raw_phone)
        clean_name = sanitize_text(name) or "Intellekt Enquiry"

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT phone, resource_name, sync_status FROM google_contacts_sync WHERE phone = %s LIMIT 1",
                    (norm_phone,),
                )
                existing = cur.fetchone()
                if existing and str(existing.get("sync_status") or "").startswith(("Saved", "Already Exists")):
                    if enquiry_id:
                        cur.execute(
                            "UPDATE enquiries SET contact_saved_status = 'Already Exists', contact_saved_at = NOW() WHERE id = %s",
                            (enquiry_id,),
                        )
                    return {
                        "mode": self.mode,
                        "status": "Already Exists",
                        "masked_phone": mask_phone(norm_phone),
                        "resource_name": existing.get("resource_name"),
                    }

        resource_name = f"people/mock-{norm_phone[-4:]}"
        if self.mode == "google_people_api":
            token = await self._get_access_token()
            headers = {"Authorization": f"Bearer {token}"}
            async with httpx.AsyncClient(timeout=15.0) as client:
                search_r = await self._request_with_retry(
                    client,
                    "GET",
                    "https://people.googleapis.com/v1/people:searchContacts",
                    params={"query": norm_phone, "readMask": "names,phoneNumbers"},
                    headers=headers,
                )
                results = search_r.json().get("results") or []
                if results:
                    resource_name = results[0].get("person", {}).get("resourceName", resource_name)
                    status = "Already Exists (Google Contacts)"
                else:
                    create_r = await self._request_with_retry(
                        client,
                        "POST",
                        "https://people.googleapis.com/v1/people:createContact",
                        json={
                            "names": [{"givenName": clean_name}],
                            "phoneNumbers": [{"value": norm_phone, "type": "mobile"}],
                        },
                        headers=headers,
                    )
                    resource_name = create_r.json().get("resourceName", resource_name)
                    if not resource_name:
                        raise RuntimeError("Google People API did not return a resourceName for created contact.")
                    # API read-back verification: confirm contact actually exists with expected name & phone
                    verify_r = await self._request_with_retry(
                        client,
                        "GET",
                        f"https://people.googleapis.com/v1/{resource_name}",
                        params={"personFields": "names,phoneNumbers"},
                        headers=headers,
                    )
                    vdata = verify_r.json()
                    v_names = [n.get("displayName") or n.get("givenName") or "" for n in (vdata.get("names") or [])]
                    v_phones = [re.sub(r"\D", "", str(p.get("value") or "")) for p in (vdata.get("phoneNumbers") or [])]
                    name_ok = any(clean_name in n for n in v_names)
                    phone_ok = any(p.endswith(norm_phone[-10:]) for p in v_phones)
                    if not (name_ok and phone_ok):
                        raise RuntimeError(
                            f"Google Contact read-back verification failed for {resource_name}."
                        )
                    status = "Saved to Google Contacts"
        else:
            status = "Saved (Mock)"

        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO google_contacts_sync (phone, contact_name, resource_name, sync_status, synced_at)
                    VALUES (%s, %s, %s, %s, NOW())
                    ON CONFLICT (phone) DO UPDATE SET sync_status = EXCLUDED.sync_status, synced_at = NOW()
                    """,
                    (norm_phone, clean_name, resource_name, status),
                )
                if enquiry_id:
                    cur.execute(
                        "UPDATE enquiries SET contact_saved_status = %s, contact_saved_at = NOW() WHERE id = %s",
                        (status, enquiry_id),
                    )
        return {"mode": self.mode, "status": status, "masked_phone": mask_phone(norm_phone), "resource_name": resource_name}

    async def delete_contact(self, resource_name: str) -> dict[str, Any]:
        """Delete a Google Contact only when explicitly authorized by an administrator."""
        if self.mode == "mock":
            return {"mode": "mock", "status": "deleted_mock", "resource_name": resource_name}
        access_token = await self._get_access_token()
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await self._request_with_retry(
                client,
                "DELETE",
                f"https://people.googleapis.com/v1/{resource_name}:deleteContact",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if resp.status_code not in (200, 204, 404):
                raise RuntimeError(f"Google People API deleteContact failed ({resp.status_code}): {resp.text}")
        return {"mode": self.mode, "status": "deleted", "resource_name": resource_name}
