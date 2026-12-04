-- 012_simplified_workflow_contacts_and_group_invites.sql
-- Adds Google Contacts sync tracking on enquiries and one-time WhatsApp group invite deduplication.

ALTER TABLE enquiries ADD COLUMN IF NOT EXISTS contact_saved_status TEXT DEFAULT 'Pending';
ALTER TABLE enquiries ADD COLUMN IF NOT EXISTS contact_saved_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS google_contacts_sync (
    phone TEXT PRIMARY KEY,
    contact_name TEXT NOT NULL,
    resource_name TEXT,
    sync_status TEXT NOT NULL DEFAULT 'Saved',
    synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS whatsapp_group_invite_log (
    id SERIAL PRIMARY KEY,
    ia_number TEXT NOT NULL,
    group_key TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    wamid TEXT,
    sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (ia_number, group_key)
);
