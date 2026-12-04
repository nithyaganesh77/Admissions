-- 013_railway_enquiry_sync_state.sql
-- Tracks baseline and incremental read-only enquiry sync progress from Railway PostgreSQL.

CREATE TABLE IF NOT EXISTS railway_enquiry_sync_state (
    id INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    baseline_initialized BOOLEAN NOT NULL DEFAULT FALSE,
    baseline_max_id INTEGER NOT NULL DEFAULT 0,
    baseline_count INTEGER NOT NULL DEFAULT 0,
    baseline_initialized_at TIMESTAMPTZ,
    last_synced_id INTEGER NOT NULL DEFAULT 0,
    synced_count INTEGER NOT NULL DEFAULT 0,
    last_run_at TIMESTAMPTZ,
    last_status TEXT NOT NULL DEFAULT 'Disabled',
    last_error TEXT
);

INSERT INTO railway_enquiry_sync_state (id)
VALUES (1)
ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS railway_enquiry_sync_seen (
    remote_id INTEGER PRIMARY KEY,
    remote_enq_id TEXT,
    local_enquiry_id UUID,
    contact_sync_status TEXT,
    synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
