"""
Secure Interactive Meta Cloud API Phone Registration Helper.

Registers ONLY the dedicated production phone number ID 1537209342802664 (+919500083934)
using the official POST /v22.0/1537209342802664/register endpoint.

Security guarantees:
- Prompts for the 6-digit two-step verification PIN using masked terminal input (getpass);
  the PIN is never echoed, logged, stored on disk, or passed on any command line.
- Reads WHATSAPP_ACCESS_TOKEN in memory from Railway Admissions service variables without
  ever printing the token.
- Hard-locks Phone Number ID to 1537209342802664 so no existing WhatsApp number can be modified.
- Does not send any WhatsApp messages or modify WHATSAPP_SEND_ENABLED / automation flags.
"""
from __future__ import annotations

import getpass
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request

TARGET_PHONE_NUMBER_ID = "1537209342802664"
TARGET_DISPLAY_PHONE = "+91 95000 83934"
DEFAULT_API_VERSION = "v22.0"


def _load_railway_whatsapp_vars() -> dict[str, str]:
    cmd = ["railway.cmd" if sys.platform.startswith("win") else "railway", "variable", "list", "--service", "Admissions", "--kv"]
    raw = subprocess.check_output(cmd, text=True)
    out: dict[str, str] = {}
    for line in raw.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            if k in ("WHATSAPP_ACCESS_TOKEN", "WHATSAPP_API_VERSION", "WHATSAPP_PHONE_NUMBER_ID"):
                out[k] = v.strip()
    return out


def _graph_request(method: str, url: str, token: str, payload: dict | None = None) -> tuple[int, dict | str]:
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
            try:
                return resp.status, json.loads(body)
            except Exception:
                return resp.status, body
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        try:
            return exc.code, json.loads(body)
        except Exception:
            return exc.code, body


def main() -> int:
    print(f"Target Phone Number ID : {TARGET_PHONE_NUMBER_ID} ({TARGET_DISPLAY_PHONE})")
    print("Loading WHATSAPP_ACCESS_TOKEN securely in memory from Railway Admissions...")
    rv = _load_railway_whatsapp_vars()
    token = rv.get("WHATSAPP_ACCESS_TOKEN", "")
    api_ver = rv.get("WHATSAPP_API_VERSION") or DEFAULT_API_VERSION
    configured_id = rv.get("WHATSAPP_PHONE_NUMBER_ID", "")

    if not token:
        print("ERROR: WHATSAPP_ACCESS_TOKEN is not set on Railway Admissions.")
        return 1
    if configured_id and configured_id != TARGET_PHONE_NUMBER_ID:
        print(f"ERROR: Railway WHATSAPP_PHONE_NUMBER_ID ({configured_id}) does not match expected {TARGET_PHONE_NUMBER_ID}. Aborting.")
        return 1

    # Pre-check current status (read-only)
    fields = "id,display_phone_number,verified_name,code_verification_status,status,platform_type,name_status,is_pin_enabled"
    st_pre, pre = _graph_request("GET", f"https://graph.facebook.com/{api_ver}/{TARGET_PHONE_NUMBER_ID}?fields={fields}", token)
    print(f"\nPre-registration status (HTTP {st_pre}):")
    print(json.dumps(pre, indent=2))
    if st_pre != 200 or not isinstance(pre, dict):
        print("ERROR: Could not read phone number status; aborting registration.")
        return 1
    if pre.get("code_verification_status") != "VERIFIED":
        print("ERROR: Phone number code_verification_status is not VERIFIED; complete OTP verification first.")
        return 1

    print("\nEnter your 6-digit WhatsApp two-step verification PIN (input is hidden):")
    pin1 = getpass.getpass("6-digit PIN: ").strip()
    if not re.fullmatch(r"\d{6}", pin1):
        print("ERROR: PIN must be exactly 6 numeric digits.")
        return 1
    pin2 = getpass.getpass("Confirm 6-digit PIN: ").strip()
    if pin1 != pin2:
        print("ERROR: PIN entries do not match. Aborting.")
        return 1

    confirm = input(f"Type REGISTER to register {TARGET_DISPLAY_PHONE} ({TARGET_PHONE_NUMBER_ID}) on Meta Cloud API: ").strip()
    if confirm != "REGISTER":
        print("Cancelled.")
        return 0

    st_reg, reg_body = _graph_request(
        "POST",
        f"https://graph.facebook.com/{api_ver}/{TARGET_PHONE_NUMBER_ID}/register",
        token,
        payload={"messaging_product": "whatsapp", "pin": pin1},
    )
    print(f"\nPOST /{TARGET_PHONE_NUMBER_ID}/register response (HTTP {st_reg}):")
    print(json.dumps(reg_body, indent=2))

    # Post-check registration & health status (read-only)
    post_fields = f"{fields},health_status"
    st_post, post = _graph_request("GET", f"https://graph.facebook.com/{api_ver}/{TARGET_PHONE_NUMBER_ID}?fields={post_fields}", token)
    print(f"\nPost-registration status (HTTP {st_post}):")
    print(json.dumps(post, indent=2))
    return 0 if st_reg == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
