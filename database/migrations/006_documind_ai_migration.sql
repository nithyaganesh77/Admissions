-- ==============================================================================
-- Intellekt Academy - Migration 006: DocuMind AI Receipt Integration
-- Non-destructive migration: preserves historical gimbooks_invoice_no records.
-- ==============================================================================

ALTER TABLE students ADD COLUMN IF NOT EXISTS documind_receipt_no VARCHAR(64);
ALTER TABLE students ADD COLUMN IF NOT EXISTS receipt_pdf_url TEXT;

ALTER TABLE payments ADD COLUMN IF NOT EXISTS documind_receipt_no VARCHAR(64);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS receipt_pdf_url TEXT;

ALTER TABLE billing_queue ADD COLUMN IF NOT EXISTS documind_receipt_no VARCHAR(64);

-- Preserve historical references without deleting financial records
UPDATE students
SET documind_receipt_no = gimbooks_invoice_no,
    receipt_pdf_url = invoice_pdf_url
WHERE documind_receipt_no IS NULL AND gimbooks_invoice_no IS NOT NULL;

UPDATE payments
SET documind_receipt_no = gimbooks_invoice_no,
    receipt_pdf_url = invoice_pdf_url
WHERE documind_receipt_no IS NULL AND gimbooks_invoice_no IS NOT NULL;
