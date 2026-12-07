-- 022_python_automation_worker.sql
-- Persistent PostgreSQL job queue, worker heartbeat/state, transactional outbox, and reconciliation tracking
-- replacing n8n orchestration with the dedicated Python Automation Engine.

CREATE TABLE IF NOT EXISTS automation_worker_state (
    id INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    worker_id TEXT,
    status TEXT NOT NULL DEFAULT 'idle',
    heartbeat_at TIMESTAMPTZ,
    last_sync_at TIMESTAMPTZ,
    next_sync_at TIMESTAMPTZ,
    last_sync_status TEXT,
    last_sync_error TEXT,
    started_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO automation_worker_state (id, status)
VALUES (1, 'idle')
ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS automation_jobs (
    id BIGSERIAL PRIMARY KEY,
    job_type TEXT NOT NULL,
    idempotency_key TEXT UNIQUE NOT NULL,
    ia_number TEXT,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'processing', 'completed', 'retry_scheduled', 'failed', 'needs_reconciliation')
    ),
    attempts INT NOT NULL DEFAULT 0,
    max_attempts INT NOT NULL DEFAULT 5,
    locked_by TEXT,
    locked_at TIMESTAMPTZ,
    run_after TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_error TEXT,
    ambiguous_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_automation_jobs_due
    ON automation_jobs (status, run_after);

CREATE INDEX IF NOT EXISTS idx_automation_jobs_locked
    ON automation_jobs (locked_at)
    WHERE status = 'processing';
