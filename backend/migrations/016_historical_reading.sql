ALTER TABLE reading_essays ADD COLUMN historical_at timestamptz;
ALTER TABLE reading_essays ADD COLUMN history_complete boolean;
ALTER TABLE reading_essays ADD COLUMN source_essay_id uuid;
ALTER TABLE reading_essays ADD CONSTRAINT reading_history_fields CHECK (
    (historical_at IS NULL AND history_complete IS NULL AND source_essay_id IS NULL) OR
    (historical_at IS NOT NULL AND history_complete IS NOT NULL)
);
ALTER TABLE reading_essays ADD CONSTRAINT reading_source_essay_fk
    FOREIGN KEY (owner_id, source_essay_id) REFERENCES reading_essays(owner_id,id)
    ON DELETE SET NULL (source_essay_id);
