# Security Checklist — Intellekt Academy Admissions Automation

- [x] **Secrets Management:** All API keys, DB passwords, JWT secrets, and webhook HMAC secrets loaded via `.env` (excluded from Git via `.gitignore`). `.env.example` contains placeholders only.
- [x] **Authentication & RBAC:** Dashboard & admin endpoints protected by JWT (`HS256`, configurable expiry) with `admin` and `counselor` roles. Internal n8n-to-backend calls authenticated via `X-API-Key` constant-time comparison (`hmac.compare_digest`).
- [x] **Webhook Verification:** HMAC-SHA256 signature verification (`X-Webhook-Signature`) enforced on `/api/v1/admissions/confirm` (mandatory in `APP_ENV=production`).
- [x] **Input Validation & Sanitization:** Pydantic strict schemas + `sanitize_text()` HTML stripping/escaping (XSS prevention) + `normalize_indian_phone()` E.164 `+91` validation.
- [x] **SQL Injection Prevention:** All PostgreSQL queries use parameterized `%s` placeholders (`psycopg`).
- [x] **Rate Limiting:** `slowapi` global rate limit (`120/minute`) applied to FastAPI endpoints.
- [x] **PII & Log Masking:** Phone numbers masked via `mask_phone()` (`+91******XXXX`) before writing to `automation_logs`, `whatsapp_messages_log`, `billing_queue`, or Google Sheets `Automation_Logs`.
- [x] **Secure Account Activation:** Expiring SHA-256 hashed activation tokens (`ACTIVATION_TOKEN_EXPIRE_HOURS=24`) instead of plaintext passwords over WhatsApp.
- [x] **Consent & Privacy Compliance:** `whatsapp_consent` checked before sending WhatsApp messages; official Cloud API invite links used instead of forced group additions.
- [x] **Audit Trail:** `audit_logs` records logins, billing queue completions, and manual retries.
- [ ] **Production HTTPS:** Place Nginx/Caddy/Cloudflare Tunnel with TLS 1.2+ in front of n8n, FastAPI, and Streamlit before exposing publicly.
- [ ] **Production Password Hashes:** Replace dev fallback passwords by setting bcrypt `ADMIN_PASSWORD_HASH` and `STAFF_PASSWORD_HASH` in `.env`.
