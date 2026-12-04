-- 010_billing_queue_recovery.sql
-- Add persistent retry tracking, failure reason, next_retry_at, and credential pause state to billing_queue.

ALTER TABLE billing_queue ADD COLUMN IF NOT EXISTS transaction_ref TEXT;
ALTER TABLE billing_queue ADD COLUMN IF NOT EXISTS installment_number INT DEFAULT 1;
ALTER TABLE billing_queue ADD COLUMN IF NOT EXISTS retry_count INT NOT NULL DEFAULT 0;
ALTER TABLE billing_queue ADD COLUMN IF NOT EXISTS last_error TEXT;
ALTER TABLE billing_queue ADD COLUMN IF NOT EXISTS next_retry_at TIMESTAMPTZ;
ALTER TABLE billing_queue ADD COLUMN IF NOT EXISTS paused_reason TEXT;
ALTER TABLE billing_queue ADD COLUMN IF NOT EXISTS documind_document_id TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_billing_queue_tx_ref_unique
    ON billing_queue (transaction_ref)
    WHERE transaction_ref IS NOT NULL;

ALTER TABLE billing_queue DROP CONSTRAINT IF EXISTS billing_queue_status_check;
ALTER TABLE billing_queue ADD CONSTRAINT billing_queue_status_check
    CHECK (status IN ('Pending', 'Completed', 'Failed', 'Cancelled', 'Pending Retry', 'Paused (Invalid Credentials)', 'Requires Manual Correction'));
