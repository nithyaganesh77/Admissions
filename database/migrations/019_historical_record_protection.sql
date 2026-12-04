-- 019: Strict Historical Record Protection & Production Activation Baseline

CREATE TABLE IF NOT EXISTS historical_student_baseline (
    roll_no VARCHAR(50) PRIMARY KEY,
    remote_fee_id BIGINT,
    baseline_fee_paid NUMERIC(12,2) NOT NULL DEFAULT 0,
    baseline_total_fee NUMERIC(12,2) NOT NULL DEFAULT 0,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    classification TEXT NOT NULL DEFAULT 'historical'
);

ALTER TABLE students
    ADD COLUMN IF NOT EXISTS is_historical BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS historical_classified_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS contact_retry_count INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS contact_last_retry_at TIMESTAMPTZ;

ALTER TABLE payment_first_sync_state
    ADD COLUMN IF NOT EXISTS production_activation_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS historical_baseline_captured BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS historical_baseline_count INTEGER NOT NULL DEFAULT 0;
