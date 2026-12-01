-- ==============================================================================
-- Intellekt Academy - Seed Data (Group Directory & Initial Sequence)
-- ==============================================================================

INSERT INTO ia_sequences (year, last_seq)
VALUES (2026, 0)
ON CONFLICT (year) DO NOTHING;

INSERT INTO group_directory (class_grade, board, whatsapp_group_jid, group_invite_link, active)
VALUES
    ('9',  'CBSE',     '120363048291048201@g.us', 'https://chat.whatsapp.com/InviteClass9CBSETest01', TRUE),
    ('10', 'CBSE',     '120363048291048291@g.us', 'https://chat.whatsapp.com/InviteClass10CBSETest02', TRUE),
    ('10', 'ISC',      '120363048291048292@g.us', 'https://chat.whatsapp.com/InviteClass10ISCTest03', TRUE),
    ('10', 'TN_State', '120363048291048293@g.us', 'https://chat.whatsapp.com/InviteClass10TNTest04', TRUE),
    ('11', 'CBSE',     '120363056473829101@g.us', 'https://chat.whatsapp.com/InviteClass11CBSETest05', TRUE),
    ('12', 'CBSE',     '120363056473829102@g.us', 'https://chat.whatsapp.com/InviteClass12CBSETest06', TRUE),
    ('12', 'TN_State', '120363091827364510@g.us', 'https://chat.whatsapp.com/InviteClass12TNTest07', TRUE),
    ('12', 'ISC',      '120363056473829104@g.us', 'https://chat.whatsapp.com/InviteClass12ISCTest08', TRUE)
ON CONFLICT (class_grade, board) DO NOTHING;
