-- ==============================================================================
-- Intellekt Academy - Migration 004: Demo Run Isolation & UI Redesign Support
-- Non-destructive migration preserving all existing records.
-- ==============================================================================

ALTER TABLE enquiries ADD COLUMN IF NOT EXISTS demo_run_id VARCHAR(64);
ALTER TABLE students ADD COLUMN IF NOT EXISTS demo_run_id VARCHAR(64);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS demo_run_id VARCHAR(64);
ALTER TABLE automation_logs ADD COLUMN IF NOT EXISTS demo_run_id VARCHAR(64);
ALTER TABLE whatsapp_messages_log ADD COLUMN IF NOT EXISTS demo_run_id VARCHAR(64);
ALTER TABLE mock_sheets_rows ADD COLUMN IF NOT EXISTS demo_run_id VARCHAR(64);

CREATE INDEX IF NOT EXISTS idx_enquiries_demo_run ON enquiries (demo_run_id) WHERE demo_run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_students_demo_run ON students (demo_run_id) WHERE demo_run_id IS NOT NULL;
