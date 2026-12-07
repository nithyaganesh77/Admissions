-- 021_group_directory_unique_board_class_subject_batch.sql
-- Replace UNIQUE (class_grade, board) with UNIQUE (board, class_grade, subject, batch)
-- so separate groups can be configured per subject (Physics, Mathematics, Both, All) and batch/academic year.

UPDATE group_directory
SET subject = 'All'
WHERE subject IS NULL OR BTRIM(subject) = '';

UPDATE group_directory
SET batch = '26-27'
WHERE batch IS NULL OR BTRIM(batch) = '';

ALTER TABLE group_directory
    ALTER COLUMN subject SET DEFAULT 'All',
    ALTER COLUMN subject SET NOT NULL,
    ALTER COLUMN batch SET DEFAULT '26-27',
    ALTER COLUMN batch SET NOT NULL;

ALTER TABLE group_directory
    DROP CONSTRAINT IF EXISTS group_directory_class_grade_board_key;

ALTER TABLE group_directory
    DROP CONSTRAINT IF EXISTS group_directory_board_class_subject_batch_key;

ALTER TABLE group_directory
    ADD CONSTRAINT group_directory_board_class_subject_batch_key
    UNIQUE (board, class_grade, subject, batch);
