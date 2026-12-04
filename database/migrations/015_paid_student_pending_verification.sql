-- 015_paid_student_pending_verification.sql
-- Widens onboarding_status for 'Payment recorded — receipt pending verification'
-- and tracks baseline_max_fee_id / last_synced_fee_id on payment_first_sync_state.

ALTER TABLE students ALTER COLUMN onboarding_status TYPE TEXT;
ALTER TABLE students DROP CONSTRAINT IF EXISTS students_onboarding_status_check;
ALTER TABLE students ADD CONSTRAINT students_onboarding_status_check CHECK (
    onboarding_status = ANY (ARRAY[
        'Pending',
        'In Progress',
        'Completed',
        'Partial_Failed',
        'Payment recorded — receipt pending verification'
    ])
);

ALTER TABLE payment_first_sync_state
    ADD COLUMN IF NOT EXISTS baseline_max_fee_id INTEGER NOT NULL DEFAULT 191,
    ADD COLUMN IF NOT EXISTS last_synced_fee_id INTEGER NOT NULL DEFAULT 191;

CREATE TABLE IF NOT EXISTS payment_first_fee_seen (
    remote_fee_id INTEGER PRIMARY KEY,
    roll_no TEXT NOT NULL,
    fee_paid INTEGER NOT NULL,
    receipt_verification_status TEXT NOT NULL,
    synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
