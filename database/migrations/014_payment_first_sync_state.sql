-- 014_payment_first_sync_state.sql
-- Tracks baseline and incremental payment-first synchronization from Railway public.fee_payments.

CREATE TABLE IF NOT EXISTS payment_first_sync_state (
    id INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    source_db TEXT NOT NULL DEFAULT 'shortline.proxy.rlwy.net:34052',
    baseline_initialized BOOLEAN NOT NULL DEFAULT FALSE,
    baseline_max_payment_id INTEGER NOT NULL DEFAULT 0,
    baseline_payment_count INTEGER NOT NULL DEFAULT 0,
    baseline_initialized_at TIMESTAMPTZ,
    last_synced_payment_id INTEGER NOT NULL DEFAULT 0,
    synced_count INTEGER NOT NULL DEFAULT 0,
    last_run_at TIMESTAMPTZ,
    last_status TEXT NOT NULL DEFAULT 'Disabled',
    last_error TEXT
);

INSERT INTO payment_first_sync_state (id)
VALUES (1)
ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS payment_first_sync_seen (
    remote_payment_id INTEGER PRIMARY KEY,
    source_db TEXT NOT NULL DEFAULT 'shortline.proxy.rlwy.net:34052',
    fee_id INTEGER,
    roll_no TEXT,
    ia_number TEXT,
    transaction_ref TEXT,
    documind_document_id TEXT,
    documind_receipt_no TEXT,
    contact_sync_status TEXT,
    whatsapp_invite_status TEXT,
    is_first_payment BOOLEAN NOT NULL DEFAULT FALSE,
    academic_year_from TEXT,
    academic_year_to TEXT,
    batch TEXT,
    synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
