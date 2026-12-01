-- ==============================================================================
-- Intellekt Academy - Migration 005: Safely Isolate Historical Test Records
-- Tags ONLY explicit automated/demo test names with demo_run_id = 'LEGACY-TEST'
-- so the operational dashboard starts clean without deleting any records.
-- ==============================================================================

UPDATE enquiries
SET demo_run_id = 'LEGACY-TEST'
WHERE demo_run_id IS NULL
  AND (
      student_name ILIKE 'Test Student%'
      OR student_name ILIKE 'Sibling%'
      OR student_name ILIKE 'Playwright Student%'
      OR student_name ILIKE 'Lifecycle Student%'
      OR student_name ILIKE 'Aarav Sharma%'
      OR student_name ILIKE 'Diya Sharma%'
      OR student_name ILIKE 'Guided Demo%'
  );

UPDATE students
SET demo_run_id = 'LEGACY-TEST'
WHERE demo_run_id IS NULL
  AND (
      student_name ILIKE 'Test Student%'
      OR student_name ILIKE 'Concurrent Student%'
      OR student_name ILIKE 'Tracker Student%'
      OR student_name ILIKE 'Lifecycle Student%'
      OR student_name ILIKE 'IB Student%'
      OR student_name ILIKE 'Fail Student%'
      OR student_name ILIKE 'FailTest%'
      OR student_name ILIKE 'Guided Demo%'
  );

UPDATE payments p
SET demo_run_id = 'LEGACY-TEST'
FROM students s
WHERE p.student_id = s.id
  AND p.demo_run_id IS NULL
  AND s.demo_run_id = 'LEGACY-TEST';

UPDATE whatsapp_messages_log w
SET demo_run_id = 'LEGACY-TEST'
FROM students s
WHERE w.ia_number = s.ia_number
  AND w.demo_run_id IS NULL
  AND s.demo_run_id = 'LEGACY-TEST';

UPDATE mock_sheets_rows m
SET demo_run_id = 'LEGACY-TEST'
FROM students s
WHERE m.row_key = s.ia_number
  AND m.demo_run_id IS NULL
  AND s.demo_run_id = 'LEGACY-TEST';
