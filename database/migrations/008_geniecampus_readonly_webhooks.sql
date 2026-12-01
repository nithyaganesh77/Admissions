-- 008_geniecampus_readonly_webhooks.sql
-- Durable webhook event deduplication, replay protection, and PII-masked audit log
-- for the GenieCampus read-only downstream integration.

CREATE TABLE IF NOT EXISTS geniecampus_webhook_events (
    id SERIAL PRIMARY KEY,
    event_id TEXT UNIQUE NOT NULL,
    event_type TEXT NOT NULL,
    occurred_at TIMESTAMPTZ,
    signature_verified BOOLEAN NOT NULL DEFAULT FALSE,
    ia_number TEXT,
    payment_id TEXT,
    enquiry_id TEXT,
    processing_status TEXT NOT NULL DEFAULT 'received',
    payload_masked JSONB NOT NULL DEFAULT '{}'::jsonb,
    downstream_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_message TEXT,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_gc_webhook_events_type_received
    ON geniecampus_webhook_events (event_type, received_at DESC);

CREATE INDEX IF NOT EXISTS idx_gc_webhook_events_ia
    ON geniecampus_webhook_events (ia_number);

CREATE INDEX IF NOT EXISTS idx_gc_webhook_events_payment
    ON geniecampus_webhook_events (payment_id);
