-- 011_whatsapp_cloud_api.sql
-- Official Meta WhatsApp Business Cloud API consent, persistent outbox, and webhook tracking.

CREATE TABLE IF NOT EXISTS whatsapp_consent_records (
    phone TEXT PRIMARY KEY,
    consent_granted BOOLEAN NOT NULL DEFAULT FALSE,
    opt_out BOOLEAN NOT NULL DEFAULT FALSE,
    consent_source TEXT,
    consent_timestamp TIMESTAMPTZ,
    guardian_authorized BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS whatsapp_outbox (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    idempotency_key TEXT UNIQUE NOT NULL,
    ia_number TEXT,
    masked_phone TEXT NOT NULL,
    template_name TEXT NOT NULL,
    category TEXT DEFAULT 'UTILITY',
    body_params JSONB NOT NULL DEFAULT '[]'::jsonb,
    document_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    wamid TEXT,
    retry_count INT NOT NULL DEFAULT 0,
    next_retry_at TIMESTAMPTZ,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_wa_outbox_status ON whatsapp_outbox (status, next_retry_at);
CREATE INDEX IF NOT EXISTS idx_wa_outbox_wamid ON whatsapp_outbox (wamid);

CREATE TABLE IF NOT EXISTS whatsapp_webhook_events (
    event_key TEXT UNIQUE NOT NULL,
    wamid TEXT,
    status TEXT,
    raw_payload_masked JSONB NOT NULL DEFAULT '{}'::jsonb,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
