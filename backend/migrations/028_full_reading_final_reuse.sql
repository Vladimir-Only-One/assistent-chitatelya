ALTER TABLE reading_essays DROP CONSTRAINT reading_history_fields;
ALTER TABLE reading_essays ADD CONSTRAINT reading_history_fields CHECK (
    (historical_at IS NULL AND history_complete IS NULL AND
        (source_essay_id IS NULL OR settings->>'generator' IN ('full-reading-1', 'full-reading-2', 'full-reading-3', 'full-reading-4', 'full-reading-5'))) OR
    (historical_at IS NOT NULL AND history_complete IS NOT NULL)
);
ALTER TABLE full_reading_plans ADD COLUMN reuse_plan_id uuid;
ALTER TABLE full_reading_plans ADD CONSTRAINT full_reading_reuse_source
    FOREIGN KEY (owner_id, reuse_plan_id) REFERENCES full_reading_plans(owner_id, id) ON DELETE CASCADE;
