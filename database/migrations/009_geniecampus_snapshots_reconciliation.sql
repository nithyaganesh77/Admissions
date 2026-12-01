-- 009_geniecampus_snapshots_reconciliation.sql
-- Additive tables in Intellekt Automation DB for GenieCampus read-only webhook inbox,
-- snapshots, and reconciliation state. Never modifies GenieCampus DB.

CREATE TABLE IF NOT EXISTS geniecampus_webhook_inbox (
    id SERIAL PRIMARY KEY,
    event_id TEXT UNIQUE NOT NULL,
    payload_hash TEXT NOT NULL,
    event_type TEXT NOT NULL,
    occurred_at TIMESTAMPTZ,
    signature_verified BOOLEAN NOT NULL DEFAULT FALSE,
    processing_state TEXT NOT NULL DEFAULT 'queued',
    retry_count INT NOT NULL DEFAULT 0,
    last_error TEXT,
    raw_payload_masked JSONB NOT NULL DEFAULT '{}'::jsonb,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS geniecampus_student_snapshots (
    ia_number TEXT PRIMARY KEY,
    student_name TEXT,
    parent_name TEXT,
    class_grade TEXT,
    board TEXT,
    admission_status TEXT,
    activation_status TEXT DEFAULT 'pending',
    total_agreed_fee NUMERIC(12,2),
    paid_amount NUMERIC(12,2),
    balance_amount NUMERIC(12,2),
    last_event_id TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS geniecampus_enquiry_snapshots (
    enquiry_id TEXT PRIMARY KEY,
    student_name TEXT,
    class_board TEXT,
    status TEXT,
    last_event_id TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS geniecampus_payment_snapshots (
    payment_id TEXT PRIMARY KEY,
    ia_number TEXT NOT NULL,
    amount NUMERIC(12,2) NOT NULL,
    installment_number INT,
    payment_method TEXT,
    documind_receipt_no TEXT,
    documind_document_id TEXT,
    last_event_id TEXT,
    confirmed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS geniecampus_reconciliation_state (
    id SERIAL PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_key TEXT NOT NULL,
    last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sync_status TEXT NOT NULL,
    detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (entity_type, entity_key)
);
