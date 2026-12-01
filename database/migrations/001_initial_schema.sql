-- ==============================================================================
-- Intellekt Academy - Phase 1 Admission & Onboarding Automation
-- Migration 001: Initial Schema
-- ==============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. Transaction-safe IA Number sequence table
CREATE TABLE IF NOT EXISTS ia_sequences (
    year INT PRIMARY KEY,
    last_seq INT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE FUNCTION next_ia_number(p_year INT DEFAULT EXTRACT(YEAR FROM CURRENT_DATE)::INT)
RETURNS VARCHAR(20)
LANGUAGE plpgsql
AS $$
DECLARE
    v_seq INT;
BEGIN
    INSERT INTO ia_sequences (year, last_seq, updated_at)
    VALUES (p_year, 1, NOW())
    ON CONFLICT (year) DO UPDATE
        SET last_seq = ia_sequences.last_seq + 1,
            updated_at = NOW()
    RETURNING last_seq INTO v_seq;

    RETURN 'IA-' || p_year::TEXT || '-' || LPAD(v_seq::TEXT, 4, '0');
END;
$$;

-- 2. Enquiries
CREATE TABLE IF NOT EXISTS enquiries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    external_lead_id VARCHAR(64) UNIQUE,
    student_name VARCHAR(150) NOT NULL,
    parent_name VARCHAR(150) NOT NULL,
    parent_phone VARCHAR(15) NOT NULL,
    student_phone VARCHAR(15),
    class_grade VARCHAR(30) NOT NULL,
    board VARCHAR(50) NOT NULL,
    subjects TEXT[] NOT NULL DEFAULT '{}',
    enquiry_source VARCHAR(30) NOT NULL CHECK (enquiry_source IN ('walk_in', 'phone_call', 'whatsapp', 'web_form')),
    enquiry_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    followup_status VARCHAR(30) NOT NULL DEFAULT 'New' CHECK (followup_status IN ('New', 'Follow-up', 'Converted', 'Closed', 'Lost')),
    next_followup_at TIMESTAMPTZ,
    assigned_counselor VARCHAR(100) DEFAULT 'Admissions Desk',
    whatsapp_consent BOOLEAN NOT NULL DEFAULT FALSE,
    interaction_history JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_enquiries_parent_phone ON enquiries (parent_phone);
CREATE INDEX IF NOT EXISTS idx_enquiries_sibling_lookup ON enquiries (parent_phone, LOWER(student_name));
CREATE INDEX IF NOT EXISTS idx_enquiries_followup ON enquiries (followup_status, next_followup_at);

-- 3. Confirmed Students / Admissions
CREATE TABLE IF NOT EXISTS students (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ia_number VARCHAR(20) UNIQUE NOT NULL,
    enquiry_id UUID REFERENCES enquiries(id) ON DELETE SET NULL,
    admission_date DATE NOT NULL DEFAULT CURRENT_DATE,
    student_name VARCHAR(150) NOT NULL,
    parent_name VARCHAR(150) NOT NULL,
    class_grade VARCHAR(30) NOT NULL,
    board VARCHAR(50) NOT NULL,
    subjects TEXT[] NOT NULL DEFAULT '{}',
    parent_phone VARCHAR(15) NOT NULL,
    student_phone VARCHAR(15),
    whatsapp_consent BOOLEAN NOT NULL DEFAULT FALSE,
    gross_fee NUMERIC(12, 2) NOT NULL CHECK (gross_fee >= 0),
    discount_amount NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
    agreed_fee NUMERIC(12, 2) NOT NULL CHECK (agreed_fee >= 0),
    paid_amount NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (paid_amount >= 0),
    balance_fee NUMERIC(12, 2) GENERATED ALWAYS AS (GREATEST(agreed_fee - paid_amount, 0)) STORED,
    total_terms INT NOT NULL DEFAULT 1 CHECK (total_terms >= 1),
    next_due_date DATE,
    payment_status VARCHAR(30) NOT NULL DEFAULT 'Pending' CHECK (payment_status IN ('Pending', 'Partial', 'Paid', 'Overdue')),
    admission_status VARCHAR(30) NOT NULL DEFAULT 'Converted',
    onboarding_status VARCHAR(40) NOT NULL DEFAULT 'Pending' CHECK (onboarding_status IN ('Pending', 'In Progress', 'Completed', 'Partial_Failed')),
    gimbooks_invoice_no VARCHAR(64),
    invoice_pdf_url TEXT,
    activation_token_hash VARCHAR(128),
    activation_token_expires_at TIMESTAMPTZ,
    account_activated BOOLEAN NOT NULL DEFAULT FALSE,
    idempotency_key VARCHAR(128) UNIQUE,
    last_reminder_sent_at TIMESTAMPTZ,
    last_reminder_type VARCHAR(30),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_students_ia_number ON students (ia_number);
CREATE INDEX IF NOT EXISTS idx_students_parent_phone ON students (parent_phone);
CREATE INDEX IF NOT EXISTS idx_students_due_date ON students (next_due_date) WHERE balance_fee > 0;

-- 4. Payment History
CREATE TABLE IF NOT EXISTS payments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id UUID NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    ia_number VARCHAR(20) NOT NULL,
    transaction_ref VARCHAR(128) UNIQUE NOT NULL,
    installment_no INT NOT NULL DEFAULT 1,
    amount NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
    payment_method VARCHAR(40) NOT NULL DEFAULT 'UPI',
    payment_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    verified BOOLEAN NOT NULL DEFAULT TRUE,
    gimbooks_invoice_no VARCHAR(64),
    invoice_pdf_url TEXT,
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_payments_ia_number ON payments (ia_number);

-- 5. Billing Queue (GimBooks Fallback)
CREATE TABLE IF NOT EXISTS billing_queue (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id UUID NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    payment_id UUID REFERENCES payments(id) ON DELETE SET NULL,
    ia_number VARCHAR(20) NOT NULL,
    customer_name VARCHAR(150) NOT NULL,
    customer_phone VARCHAR(15) NOT NULL,
    amount_paid NUMERIC(12, 2) NOT NULL,
    agreed_fee NUMERIC(12, 2) NOT NULL,
    balance_fee NUMERIC(12, 2) NOT NULL,
    total_terms INT NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Completed', 'Failed')),
    invoice_number VARCHAR(64),
    invoice_pdf_url TEXT,
    resume_webhook_url TEXT,
    operator_notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);

-- 6. WhatsApp Batch Group Directory
CREATE TABLE IF NOT EXISTS group_directory (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    class_grade VARCHAR(30) NOT NULL,
    board VARCHAR(50) NOT NULL,
    whatsapp_group_jid VARCHAR(100),
    group_invite_link TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (class_grade, board)
);

-- 7. Webhook Idempotency Guard
CREATE TABLE IF NOT EXISTS webhook_idempotency (
    event_key VARCHAR(150) PRIMARY KEY,
    workflow_name VARCHAR(100) NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'processing',
    response_payload JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 8. Automation Execution Logs (Masked PII)
CREATE TABLE IF NOT EXISTS automation_logs (
    id BIGSERIAL PRIMARY KEY,
    workflow_name VARCHAR(100) NOT NULL,
    execution_id VARCHAR(100),
    ia_number VARCHAR(20),
    status VARCHAR(30) NOT NULL CHECK (status IN ('success', 'error', 'warning', 'retrying')),
    error_message TEXT,
    retry_count INT NOT NULL DEFAULT 0,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_automation_logs_status ON automation_logs (status, created_at DESC);

-- 9. WhatsApp Delivery Logs
CREATE TABLE IF NOT EXISTS whatsapp_messages_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ia_number VARCHAR(20),
    recipient_phone_masked VARCHAR(25) NOT NULL,
    template_name VARCHAR(100) NOT NULL,
    message_type VARCHAR(50) NOT NULL,
    provider VARCHAR(30) NOT NULL DEFAULT 'cloud_api',
    provider_message_id VARCHAR(128),
    status VARCHAR(30) NOT NULL DEFAULT 'queued',
    error_detail TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 10. Security Audit Logs
CREATE TABLE IF NOT EXISTS audit_logs (
    id BIGSERIAL PRIMARY KEY,
    actor VARCHAR(100) NOT NULL,
    role VARCHAR(50) NOT NULL,
    action VARCHAR(100) NOT NULL,
    resource VARCHAR(100) NOT NULL,
    ip_address VARCHAR(64),
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
