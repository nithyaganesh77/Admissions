"""
Generate a clean, gitignored Railway Raw Editor env file at:
  backups/railway_cutover/admissions_railway.env

Reads secrets from local .env without printing any secret values to stdout,
removes obsolete N8N_* and duplicate keys, wires ${{Postgres.DATABASE_URL}},
and enforces all safety gates disabled until authorized activation.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_ENV = ROOT / ".env"
OUT_ENV = ROOT / "backups" / "railway_cutover" / "admissions_railway.env"

OBSOLETE_PREFIXES = ("N8N_",)
OBSOLETE_KEYS = {"POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"}

SAFE_OVERRIDES = {
    "APP_ENV": "production",
    "TEST_MODE": "false",
    "DATABASE_URL": "${{Postgres.DATABASE_URL}}",
    "STATIC_DASHBOARD_DIR": "/app/static_dashboard",
    "CORS_ALLOWED_ORIGINS": "https://admissions-production.up.railway.app",
    # All cloud automation and outbound integrations kept disabled until authorized
    "ENABLE_EMBEDDED_WORKER": "false",
    "ENABLE_IN_PROCESS_SYNC": "false",
    "GENIECAMPUS_PAYMENT_SYNC_ENABLED": "false",
    "GENIECAMPUS_READONLY_SYNC_ENABLED": "false",
    "GENIECAMPUS_WEBHOOK_ENABLED": "false",
    "DOCUMIND_MODE": "mock",
    "DOCUMIND_ACADEMY_MOCK_MODE": "true",
    "DOCUMIND_PRODUCTION_ACK_ENABLED": "false",
    "GOOGLE_CONTACTS_MODE": "mock",
    "GOOGLE_CONTACTS_PRODUCTION_ENABLED": "false",
    "WHATSAPP_MODE": "remote_test",
    "WHATSAPP_SEND_ENABLED": "false",
}


def main() -> None:
    if not SRC_ENV.exists():
        raise FileNotFoundError(f"Missing {SRC_ENV}")

    parsed: dict[str, str] = {}
    for raw_line in SRC_ENV.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip()
        if key in OBSOLETE_KEYS or key.startswith(OBSOLETE_PREFIXES):
            continue
        parsed[key] = v.strip()

    for k, v in SAFE_OVERRIDES.items():
        parsed[k] = v

    OUT_ENV.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Safe Railway Raw Editor env for project 'positive-consideration', service 'Admissions'",
        "# Update CORS_ALLOWED_ORIGINS with your exact Railway Admissions public domain.",
    ]
    for k in sorted(parsed.keys()):
        lines.append(f"{k}={parsed[k]}")

    OUT_ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Generated {OUT_ENV} ({len(parsed)} variables; no secrets printed).")


if __name__ == "__main__":
    main()
