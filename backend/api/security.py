import hashlib
import hmac
import html
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext

from api.config import get_settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
bearer_scheme = HTTPBearer(auto_error=False)

INDIAN_MOBILE_REGEX = re.compile(r"^\+91[6-9]\d{9}$")


def normalize_indian_phone(raw_phone: Optional[str]) -> str:
    """
    Normalize an Indian mobile number to +91XXXXXXXXXX format.
    Strips spaces, dashes, parentheses, leading 0, or 91 prefix.
    Raises ValueError if the resulting number is not a valid 10-digit Indian mobile.
    """
    if not raw_phone:
        raise ValueError("Phone number is required")

    digits = re.sub(r"\D", "", str(raw_phone).strip())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]

    normalized = f"+91{digits}"
    if not INDIAN_MOBILE_REGEX.match(normalized):
        raise ValueError("Invalid Indian mobile number; expected 10 digits starting with 6-9")
    return normalized


def mask_phone(phone: Optional[str]) -> str:
    """Mask a phone number for logs (e.g. +919876543210 -> +91******3210)."""
    if not phone:
        return ""
    s = str(phone)
    if len(s) <= 4:
        return "****"
    if len(s) >= 13 and s.startswith("+91"):
        return f"+91******{s[-4:]}"
    return f"****{s[-4:]}"


def sanitize_text(value: Optional[str]) -> str:
    """Strip HTML tags and escape special characters to prevent XSS."""
    if not value:
        return ""
    cleaned = re.sub(r"<[^>]*?>", "", str(value))
    return html.escape(cleaned.strip(), quote=False)


def generate_activation_token(expire_hours: int = 24) -> tuple[str, str, datetime]:
    """
    Generate a secure random activation token, its SHA-256 hash, and expiration timestamp.
    Plaintext passwords are never generated or sent.
    """
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    expires_at = datetime.now(timezone.utc) + timedelta(hours=expire_hours)
    return raw_token, token_hash, expires_at


def verify_webhook_hmac(payload_bytes: bytes, signature_header: Optional[str]) -> bool:
    """Verify HMAC-SHA256 webhook signature (hex digest or sha256=<hex>)."""
    settings = get_settings()
    if not signature_header:
        return False
    provided = signature_header.removeprefix("sha256=").strip()
    expected = hmac.new(
        settings.webhook_secret.encode("utf-8"),
        payload_bytes,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(provided, expected)


def verify_meta_whatsapp_signature(payload_bytes: bytes, signature_header: Optional[str]) -> tuple[bool, str]:
    """Verify Meta WhatsApp Cloud API X-Hub-Signature-256: sha256=<hex> using WHATSAPP_APP_SECRET."""
    settings = get_settings()
    secret = settings.whatsapp_app_secret or (settings.webhook_secret if settings.whatsapp_mode == "mock" else "")
    if not secret:
        return False, "WHATSAPP_APP_SECRET is not configured"
    if not signature_header or not signature_header.startswith("sha256="):
        return False, "Missing or invalid X-Hub-Signature-256 header"
    provided = signature_header.removeprefix("sha256=").strip().lower()
    expected = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(provided, expected):
        return False, "Invalid Meta webhook signature"
    return True, "ok"


_WEBHOOK_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


def check_webhook_rate_limit(client_key: str, limit_per_min: Optional[int] = None) -> None:
    """Simple sliding-window rate limiter (per minute) for incoming webhook endpoints."""
    settings = get_settings()
    limit = limit_per_min or settings.geniecampus_webhook_rate_limit_per_min
    now = time.time()
    cutoff = now - 60.0
    bucket = _WEBHOOK_RATE_BUCKETS[client_key]
    while bucket and bucket[0] < cutoff:
        bucket.popleft()
    if len(bucket) >= limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Webhook rate limit exceeded",
        )
    bucket.append(now)


def verify_geniecampus_webhook_signature(
    payload_bytes: bytes,
    timestamp_header: Optional[str],
    signature_header: Optional[str],
) -> tuple[bool, str]:
    """
    Verify GenieCampus webhook HMAC-SHA256 signature and timestamp freshness:
    Signature input = f"{timestamp}.{raw_body_utf8}", header = "sha256=<hex>".
    """
    settings = get_settings()
    secret = settings.geniecampus_webhook_secret or (
        settings.webhook_secret if settings.geniecampus_mode == "mock" else ""
    )
    if not secret:
        return False, "GENIECAMPUS_WEBHOOK_SECRET is not configured"
    if not timestamp_header or not signature_header:
        return False, "Missing X-Intellekt-Timestamp or X-Intellekt-Signature header"

    try:
        ts = int(str(timestamp_header).strip())
    except ValueError:
        return False, "Invalid X-Intellekt-Timestamp"

    now = int(time.time())
    if abs(now - ts) > settings.geniecampus_webhook_max_age_seconds:
        return False, "Stale webhook timestamp (replay protection)"

    if not signature_header.startswith("sha256="):
        return False, "Invalid signature format; expected sha256=<hex>"

    provided = signature_header.removeprefix("sha256=").strip().lower()
    signing_input = f"{ts}.".encode("utf-8") + payload_bytes
    expected = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(provided, expected):
        return False, "Invalid HMAC-SHA256 signature"
    return True, "ok"


_PII_PHONE_KEYS = {"mobile_number", "secondary_contact", "parent_mobile", "student_mobile", "phone", "parent_phone", "student_phone"}
_PII_REDACT_KEYS = {"password", "token", "activation_url", "api_key", "secret"}


def mask_pii_payload(obj: Any) -> Any:
    """Mask phones, emails, and secrets recursively before storing webhook payloads or logs."""
    if isinstance(obj, dict):
        masked: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in _PII_REDACT_KEYS:
                masked[k] = "***REDACTED***"
            elif kl in _PII_PHONE_KEYS and isinstance(v, str):
                masked[k] = mask_phone(v)
            elif kl == "email" and isinstance(v, str) and "@" in v:
                local, dom = v.split("@", 1)
                masked[k] = f"{local[:2]}***@{dom}"
            else:
                masked[k] = mask_pii_payload(v)
        return masked
    if isinstance(obj, list):
        return [mask_pii_payload(item) for item in obj]
    return obj


def require_api_key(x_api_key: Optional[str] = Header(default=None)) -> str:
    """Validate internal/n8n service API key."""
    settings = get_settings()
    if not x_api_key or not hmac.compare_digest(x_api_key, settings.backend_api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key",
        )
    return x_api_key


def create_access_token(username: str, role: str) -> str:
    settings = get_settings()
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes)
    payload = {"sub": username, "role": role, "exp": expire}
    return jwt.encode(payload, settings.jwt_secret_key, algorithm="HS256")


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> dict:
    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    settings = get_settings()
    try:
        payload = jwt.decode(credentials.credentials, settings.jwt_secret_key, algorithms=["HS256"])
        username = payload.get("sub")
        role = payload.get("role")
        if not username or not role:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
        return {"username": username, "role": role}
    except JWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired or invalid") from exc


def require_role(*allowed_roles: str):
    def _checker(user: dict = Depends(get_current_user)) -> dict:
        if user["role"] not in allowed_roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
        return user
    return _checker


def require_api_key_or_user(
    request: Request,
    x_api_key: Optional[str] = Header(default=None),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> dict:
    """Allow either n8n service API key or an authenticated dashboard user."""
    settings = get_settings()
    if x_api_key and hmac.compare_digest(x_api_key, settings.backend_api_key):
        return {"username": "n8n_service", "role": "service"}
    if credentials:
        return get_current_user(credentials)
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")
