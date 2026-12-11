-- 023_wati_sandbox_integration.sql
-- WATI API v3 / Sandbox webhook event deduplication, masked audit storage, and outbox correlation.
-- Preserves all existing Meta WhatsApp Cloud API tables and historical student protections.

ALTER TABLE whatsapp_outbox
    ADD COLUMN IF NOT EXISTS provider TEXT NOT NULL DEFAULT 'meta_cloud';

ALTER TABLE whatsapp_outbox
    ADD COLUMN IF NOT EXISTS local_message_id TEXT;

CREATE INDEX IF NOT EXISTS idx_wa_outbox_local_message_id
    ON whatsapp_outbox (local_message_id);

CREATE TABLE IF NOT EXISTS wati_webhook_events (
    id BIGSERIAL PRIMARY KEY,
    event_key TEXT UNIQUE NOT NULL,
    payload_hash TEXT NOT NULL,
    event_type TEXT NOT NULL,
    status_string TEXT,
    wati_message_id TEXT,
    local_message_id TEXT,
    whatsapp_message_id TEXT,
    conversation_id TEXT,
    channel_phone_masked TEXT,
    sender_masked TEXT,
    bsuid TEXT,
    signature_verified BOOLEAN NOT NULL DEFAULT FALSE,
    auth_method TEXT,
    processing_status TEXT NOT NULL DEFAULT 'received',
    error_code TEXT,
    error_message TEXT,
    raw_payload_masked JSONB NOT NULL DEFAULT '{}'::jsonb,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_wati_webhook_type_received
    ON wati_webhook_events (event_type, received_at DESC);

CREATE INDEX IF NOT EXISTS idx_wati_webhook_wamid
    ON wati_webhook_events (whatsapp_message_id);

CREATE INDEX IF NOT EXISTS idx_wati_webhook_local_id
    ON wati_webhook_events (local_message_id);
