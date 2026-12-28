-- Reclassify only legacy final steps with a confirmed successful response and
-- a recorded local validation failure. Preserve the previous state in the step.
ALTER TABLE reading_essays DROP CONSTRAINT reading_history_fields;
ALTER TABLE reading_essays ADD CONSTRAINT reading_history_fields CHECK (
    (historical_at IS NULL AND history_complete IS NULL AND
        (source_essay_id IS NULL OR settings->>'generator' IN
         ('full-reading-1','full-reading-2','full-reading-3','full-reading-4','full-reading-5','full-reading-6'))) OR
    (historical_at IS NOT NULL AND history_complete IS NOT NULL)
);
WITH eligible AS (
    SELECT p.owner_id, p.id, s.position, e.error_code
    FROM full_reading_plans p
    JOIN reading_essays e ON (e.owner_id,e.id)=(p.owner_id,p.essay_id)
    JOIN full_reading_steps s ON (s.owner_id,s.plan_id)=(p.owner_id,p.id)
    WHERE p.state='unknown' AND p.execution='live'
      AND p.snapshot->>'version'='full-reading-5'
      AND e.status='failed' AND e.error_code IN ('reading_invalid','reading_length')
      AND s.state='unknown' AND s.result IS NULL
      AND s.position=jsonb_array_length(p.snapshot->'steps')-1
      AND (SELECT count(*)=1 AND bool_and(u.status='succeeded')
           FROM ai_usage u WHERE u.scope_digest=p.digest AND u.scope_book_id=p.book_id
             AND u.scope_step=s.position AND u.status<>'cancelled')
), changed AS (
    UPDATE full_reading_steps s SET state='pending',
      result=jsonb_build_object('validation_error','legacy_rejected','previous_state','unknown',
                                'error_code',e.error_code), updated_at=clock_timestamp()
    FROM eligible e WHERE (s.owner_id,s.plan_id,s.position)=(e.owner_id,e.id,e.position)
    RETURNING s.owner_id,s.plan_id
)
UPDATE full_reading_plans p SET state='failed' FROM changed c
WHERE (p.owner_id,p.id)=(c.owner_id,c.plan_id);
