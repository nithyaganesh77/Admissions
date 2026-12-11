from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    test_mode: bool = True
    tz: str = "Asia/Kolkata"
    log_level: str = "INFO"

    # Security
    backend_api_key: str = "dev-backend-api-key-change-me"
    webhook_secret: str = "dev-webhook-secret-change-me"
    jwt_secret_key: str = "dev-jwt-secret-change-me"
    jwt_expire_minutes: int = 60
    activation_token_expire_hours: int = 24

    # Admin / Staff Dashboard Auth
    admin_username: str = "admin"
    admin_password_hash: str = ""
    staff_username: str = "counselor"
    staff_password_hash: str = ""
    accountant_username: str = "accountant"
    accountant_password_hash: str = ""

    # Database
    database_url: str = "postgresql://intellekt_app:intellekt_dev_pass_2026@postgres:5432/intellekt_admissions"

    # CORS / Cloud networking
    cors_allowed_origins: str = "http://localhost:8501,http://127.0.0.1:8501"
    # Integrations
    # Single-service / Worker mode
    enable_in_process_sync: bool = False
    enable_embedded_worker: bool = True
    static_dashboard_dir: str = "/app/static_dashboard"
    geniecampus_mode: str = "mock"
    geniecampus_base_url: str = "http://localhost:8000/mock/geniecampus"
    geniecampus_test_api_base_url: str = ""
    geniecampus_api_key: str = ""
    geniecampus_readonly_api_key: str = ""
    geniecampus_webhook_secret: str = ""
    geniecampus_webhook_max_age_seconds: int = 300
    geniecampus_webhook_timestamp_tolerance_seconds: int = 300
    geniecampus_webhook_rate_limit_per_min: int = 120
    geniecampus_webhook_enabled: bool = False
    geniecampus_test_mode: bool = True
    geniecampus_app_url: str = "https://play.google.com/store/apps/details?id=com.geniecampus.app"
    geniecampus_portal_url: str = "https://portal.intellektacademy.example.com/activate"

    # Railway Read-Only Enquiry Sync (disabled in payment-first workflow)
    geniecampus_readonly_db_host: str = ""
    geniecampus_readonly_db_port: int = 5432
    geniecampus_readonly_db_name: str = "railway"
    geniecampus_readonly_db_user: str = ""
    geniecampus_readonly_db_password: str = ""
    geniecampus_readonly_db_sslmode: str = "require"
    geniecampus_readonly_sync_enabled: bool = False
    geniecampus_readonly_sync_interval_seconds: int = 60

    # Payment-First Railway Sync (controlled test-only allowlist by default)
    geniecampus_payment_sync_enabled: bool = False
    geniecampus_payment_sync_interval_seconds: int = 60
    geniecampus_payment_test_only: bool = True
    geniecampus_payment_allowed_roll_nos: str = ""
    geniecampus_payment_allowed_payment_ids: str = ""
    default_academic_batch: str = "26-27"

    documind_mode: str = "remote_test"
    documind_api_base_url: str = "https://automation-website-pyp9.onrender.com"
    documind_academy_api_key: str = ""
    documind_academy_mock_mode: bool = True
    documind_production_ack_enabled: bool = False

    google_sheets_mode: str = "mock"
    google_sheets_spreadsheet_id: str = ""
    google_service_account_json_path: str = "/app/credentials/google-service-account.json"
    google_apps_script_url: str = ""
    google_apps_script_secret: str = ""
    google_contacts_mode: str = "mock"
    google_contacts_production_enabled: bool = False
    google_contacts_token: str = ""
    google_contacts_client_id: str = ""
    google_contacts_client_secret: str = ""
    google_contacts_refresh_token: str = ""

    whatsapp_mode: str = "mock"
    whatsapp_api_version: str = "v22.0"
    whatsapp_phone_number_id: str = ""
    whatsapp_business_account_id: str = ""
    whatsapp_access_token: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_webhook_verify_token: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_test_recipients: str = ""
    whatsapp_send_enabled: bool = False
    whatsapp_mock_url: str = "http://localhost:8000/mock/whatsapp"

    # WATI API v3 & Sandbox Integration (preserved separately from Meta Cloud API)
    wati_mode: str = "sandbox"
    wati_base_url: str = ""
    wati_api_key: str = ""
    wati_webhook_secret: str = ""
    wati_sandbox_test_number: str = ""
    wati_sandbox_channel: str = ""

    enable_unofficial_wa: bool = False
    unofficial_wa_base_url: str = "http://localhost:8080"
    unofficial_wa_api_key: str = ""
    unofficial_wa_instance: str = "intellekt-academy"

    reminder_days_before_due: int = 3
    reminder_overdue_interval_days: int = 3
    admin_alert_phone: str = "+919999999999"


@lru_cache
def get_settings() -> Settings:
    return Settings()
