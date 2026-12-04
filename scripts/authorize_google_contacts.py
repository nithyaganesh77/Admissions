"""
Secure local OAuth 2.0 authorization helper for Google Contacts (People API).
- Prompts the user to select their Desktop OAuth client JSON file.
- Opens Google's account-chooser + consent screen in the local browser
  (access_type=offline, prompt=consent select_account).
- Exchanges the authorization code via loopback HTTP redirect.
- Saves GOOGLE_CONTACTS_CLIENT_ID, GOOGLE_CONTACTS_CLIENT_SECRET, and
  GOOGLE_CONTACTS_REFRESH_TOKEN into .env without printing any secrets.
- Preserves GOOGLE_CONTACTS_MODE=mock until testing is explicitly approved.
"""
from __future__ import annotations

import argparse
import http.server
import json
import secrets
import threading
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path


SCOPES = "https://www.googleapis.com/auth/contacts"
DEFAULT_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def pick_credentials_file() -> Path:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askopenfilename(
            title="Select Google Desktop OAuth Credentials JSON",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        root.destroy()
        if selected:
            return Path(selected)
    except Exception:
        pass

    manual = input("Enter full path to your Desktop OAuth credentials JSON file: ").strip().strip('"')
    if not manual:
        raise SystemExit("No credentials file selected.")
    return Path(manual)


def update_env_file(
    client_id: str,
    client_secret: str,
    refresh_token: str,
    env_path: Path = DEFAULT_ENV_PATH,
    create_if_missing: bool = False,
) -> None:
    updates = {
        "GOOGLE_CONTACTS_CLIENT_ID": client_id,
        "GOOGLE_CONTACTS_CLIENT_SECRET": client_secret,
        "GOOGLE_CONTACTS_REFRESH_TOKEN": refresh_token,
    }
    if not env_path.exists():
        if not create_if_missing:
            raise FileNotFoundError(f".env not found at {env_path}")
        lines: list[str] = []
    else:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(line)

    for key, val in updates.items():
        if key not in seen:
            out.append(f"{key}={val}")

    if "GOOGLE_CONTACTS_MODE=" not in "\n".join(out):
        out.append("GOOGLE_CONTACTS_MODE=mock")

    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def load_client_from_env(env_path: Path = DEFAULT_ENV_PATH) -> tuple[str, str] | None:
    if not env_path.exists():
        return None
    vals: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip()
    cid = vals.get("GOOGLE_CONTACTS_CLIENT_ID", "")
    csec = vals.get("GOOGLE_CONTACTS_CLIENT_SECRET", "")
    if cid and csec and not cid.startswith("replace-"):
        return cid, csec
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Authorize Google Contacts OAuth 2.0 (People API).")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_PATH, help="Target env file to save credentials.")
    parser.add_argument("--credentials", type=Path, default=None, help="Optional path to Desktop OAuth JSON file.")
    args = parser.parse_args()
    env_path = args.env_file.resolve()
    is_custom_env = env_path != DEFAULT_ENV_PATH.resolve()

    from_env = None if args.credentials else load_client_from_env(env_path)
    if from_env:
        client_id, client_secret = from_env
    else:
        cred_path = args.credentials if args.credentials else pick_credentials_file()
        raw = json.loads(cred_path.read_text(encoding="utf-8"))
        cfg = raw.get("installed") or raw.get("web")
        if not cfg or not cfg.get("client_id") or not cfg.get("client_secret"):
            raise SystemExit("Invalid OAuth JSON: expected 'installed' client_id and client_secret.")
        client_id = cfg["client_id"]
        client_secret = cfg["client_secret"]
    state = secrets.token_urlsafe(24)
    result: dict[str, str] = {}
    done = threading.Event()

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            params = urllib.parse.parse_qs(parsed.query)
            if params.get("state", [""])[0] != state:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Invalid OAuth state.")
                return
            if "error" in params:
                result["error"] = params["error"][0]
            elif "code" in params:
                result["code"] = params["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                b"<html><body><h2>Authorization received.</h2>"
                b"<p>You may close this browser tab and return to the terminal.</p></body></html>"
            )
            done.set()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}"

    auth_query = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": SCOPES,
            "access_type": "offline",
            "prompt": "consent select_account",
            "state": state,
        }
    )
    auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{auth_query}"

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print("Opening Google authorization in your browser. Please select your Google Contacts Gmail account...", flush=True)
    print(f"AUTH_URL: {auth_url}", flush=True)
    webbrowser.open(auth_url)

    if not done.wait(timeout=300):
        server.shutdown()
        raise SystemExit("Timed out waiting for Google authorization callback.")
    server.shutdown()

    if "error" in result:
        raise SystemExit(f"Google authorization returned error: {result['error']}")

    token_data = urllib.parse.urlencode(
        {
            "code": result["code"],
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=token_data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        token_json = json.loads(resp.read().decode("utf-8"))

    refresh_token = token_json.get("refresh_token")
    if not refresh_token:
        raise SystemExit(
            "No refresh_token returned. Revoke prior app access in Google Account permissions and retry."
        )

    update_env_file(client_id, client_secret, refresh_token, env_path=env_path, create_if_missing=is_custom_env)
    print(f"Success: GOOGLE_CONTACTS_CLIENT_ID, GOOGLE_CONTACTS_CLIENT_SECRET, and GOOGLE_CONTACTS_REFRESH_TOKEN saved to {env_path.name}.")
    print("GOOGLE_CONTACTS_MODE remains 'mock' until you approve testing.")


if __name__ == "__main__":
    main()
