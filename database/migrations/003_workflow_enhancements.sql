-- ==============================================================================
-- Intellekt Academy - Migration 003: Consolidated Workflow Enhancements
-- Non-destructive migration preserving all existing records.
-- ==============================================================================

-- 1. Expand enquiry statuses to support full lifecycle
ALTER TABLE enquiries DROP CONSTRAINT IF EXISTS enquiries_followup_status_check;
ALTER TABLE enquiries ADD CONSTRAINT enquiries_followup_status_check
    CHECK (followup_status IN (
        'New', 'Follow-up', 'Interested', 'Not interested',
        'Pending payment', 'Converted', 'Closed', 'Lost'
    ));

-- 2. Track follow-up reminder timestamps to prevent duplicate daily reminders
ALTER TABLE enquiries ADD COLUMN IF NOT EXISTS last_followup_reminder_at TIMESTAMPTZ;

-- 3. Mock Google Sheets upsert store for duplicate-safe sync & Demo Mode previews
CREATE TABLE IF NOT EXISTS mock_sheets_rows (
    id BIGSERIAL PRIMARY KEY,
    tab_name VARCHAR(64) NOT NULL,
    row_key VARCHAR(150) NOT NULL,
    row_data JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tab_name, row_key)
);

CREATE INDEX IF NOT EXISTS idx_mock_sheets_tab ON mock_sheets_rows (tab_name, updated_at DESC);
