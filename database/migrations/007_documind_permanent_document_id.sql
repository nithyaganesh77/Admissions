-- ==============================================================================
-- Intellekt Academy - Migration 007: Permanent DocuMind Document IDs
-- ==============================================================================

ALTER TABLE students ADD COLUMN IF NOT EXISTS documind_document_id VARCHAR(128);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS documind_document_id VARCHAR(128);
