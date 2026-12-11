CREATE TABLE IF NOT EXISTS whatsapp_consent_policy (
    id INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    in_person_policy_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    policy_mode TEXT NOT NULL DEFAULT 'explicit_record_only',
    approved_by TEXT,
    approved_at TIMESTAMPTZ,
    policy_note TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO whatsapp_consent_policy (
    id,
    in_person_policy_enabled,
    policy_mode,
    approved_by,
    approved_at,
    policy_note
) VALUES (
    1,
    FALSE,
    'explicit_record_only',
    NULL,
    NULL,
    'Explicit per-student or opt-in consent required unless admin approves documented in-person admission procedure'
)
ON CONFLICT (id) DO NOTHING;

ALTER TABLE students
    ADD COLUMN IF NOT EXISTS whatsapp_auth_source TEXT,
    ADD COLUMN IF NOT EXISTS whatsapp_auth_reason TEXT;

ALTER TABLE whatsapp_outbox
    ADD COLUMN IF NOT EXISTS authorization_source TEXT,
    ADD COLUMN IF NOT EXISTS authorization_reason TEXT;
