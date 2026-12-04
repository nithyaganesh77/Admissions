-- 016_fee_paid_delta_tracking.sql
-- Tracks previous_fee_paid and last_delta on payment_first_fee_seen and allows manual verification flag.

ALTER TABLE payment_first_fee_seen
    ADD COLUMN IF NOT EXISTS previous_fee_paid INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS total_fee INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS last_delta INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

UPDATE payment_first_fee_seen
SET previous_fee_paid = fee_paid
WHERE previous_fee_paid = 0 AND fee_paid > 0;

ALTER TABLE students DROP CONSTRAINT IF EXISTS students_onboarding_status_check;
ALTER TABLE students ADD CONSTRAINT students_onboarding_status_check CHECK (
    onboarding_status = ANY (ARRAY[
        'Pending',
        'In Progress',
        'Completed',
        'Partial_Failed',
        'Payment recorded — receipt pending verification',
        'Manual verification required — fee_paid decreased'
    ])
);
