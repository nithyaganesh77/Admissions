-- 020_group_directory_optional_jid.sql
-- Ensure whatsapp_group_jid is optional (nullable) since invitations use group_invite_link.

ALTER TABLE group_directory
    ALTER COLUMN whatsapp_group_jid DROP NOT NULL;
