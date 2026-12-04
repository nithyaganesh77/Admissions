-- 017_group_directory_and_student_year.sql
-- Adds academic_year to students and subject/batch mapping to group_directory.

ALTER TABLE students
    ADD COLUMN IF NOT EXISTS academic_year TEXT;

ALTER TABLE group_directory
    ADD COLUMN IF NOT EXISTS subject TEXT DEFAULT 'All',
    ADD COLUMN IF NOT EXISTS batch TEXT DEFAULT '26-27';
