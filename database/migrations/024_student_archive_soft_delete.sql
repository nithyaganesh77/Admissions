-- 024_student_archive_soft_delete.sql
-- Adds soft-delete / archival columns to students and 'cancelled' status to automation_jobs
-- so admins can safely remove/restore students while preserving payment history, receipts, and audit trails.

ALTER TABLE students
    ADD COLUMN IF NOT EXISTS is_archived BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS archived_by VARCHAR(100),
    ADD COLUMN IF NOT EXISTS archive_reason TEXT;

CREATE INDEX IF NOT EXISTS idx_students_is_archived ON students (is_archived);

DO $$
DECLARE
    v_con_name TEXT;
BEGIN
    SELECT c.conname INTO v_con_name
    FROM pg_constraint c
    JOIN pg_class t ON c.conrelid = t.oid
    WHERE t.relname = 'automation_jobs'
      AND c.contype = 'c'
      AND pg_get_constraintdef(c.oid) ILIKE '%status%'
    LIMIT 1;
    IF v_con_name IS NOT NULL THEN
        EXECUTE format('ALTER TABLE automation_jobs DROP CONSTRAINT %I', v_con_name);
    END IF;
END $$;

ALTER TABLE automation_jobs
    ADD CONSTRAINT automation_jobs_status_check
    CHECK (status IN ('pending', 'processing', 'completed', 'retry_scheduled', 'failed', 'needs_reconciliation', 'cancelled'));
