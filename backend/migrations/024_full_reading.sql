ALTER TABLE ai_usage ADD COLUMN scope_digest text;
ALTER TABLE ai_usage ADD COLUMN scope_book_id uuid;
ALTER TABLE ai_usage ADD COLUMN scope_step integer;
ALTER TABLE ai_usage ADD COLUMN estimated_usage_usd numeric(24,12);
CREATE INDEX ai_usage_scope_idx ON ai_usage(scope_book_id,scope_digest) WHERE scope_digest IS NOT NULL;
ALTER TABLE reading_essays DROP CONSTRAINT reading_history_fields;
ALTER TABLE reading_essays ADD CONSTRAINT reading_history_fields CHECK (
    (historical_at IS NULL AND history_complete IS NULL AND
        (source_essay_id IS NULL OR settings->>'generator' = 'full-reading-1')) OR
    (historical_at IS NOT NULL AND history_complete IS NOT NULL)
);
CREATE TABLE full_reading_plans (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    book_id uuid NOT NULL,
    digest text NOT NULL,
    snapshot jsonb NOT NULL,
    expires_at timestamptz NOT NULL,
    state text NOT NULL CHECK (state IN ('prepared','confirmed','running','paused','failed','unknown','ready','revoked')),
    essay_id uuid REFERENCES reading_essays(id) ON DELETE SET NULL,
    run_id uuid REFERENCES work_runs(id) ON DELETE SET NULL,
    job_id uuid REFERENCES jobs(id) ON DELETE SET NULL,
    request_key uuid,
    execution text CHECK (execution IN ('fixture','live')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(owner_id,id), UNIQUE(owner_id,request_key),
    FOREIGN KEY(owner_id,book_id) REFERENCES books(owner_id,id) ON DELETE CASCADE
);
CREATE TABLE full_reading_items (
    owner_id uuid NOT NULL, plan_id uuid NOT NULL, item_id uuid NOT NULL,
    PRIMARY KEY(owner_id,plan_id,item_id),
    FOREIGN KEY(owner_id,plan_id) REFERENCES full_reading_plans(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY(owner_id,item_id) REFERENCES portrait_items(owner_id,id) ON DELETE CASCADE
);
CREATE TABLE full_reading_sections (
    owner_id uuid NOT NULL, plan_id uuid NOT NULL, book_id uuid NOT NULL, section_id uuid NOT NULL,
    PRIMARY KEY(owner_id,plan_id,section_id),
    FOREIGN KEY(owner_id,plan_id) REFERENCES full_reading_plans(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY(owner_id,book_id,section_id) REFERENCES book_sections(owner_id,book_id,id) ON DELETE CASCADE
);
CREATE TABLE full_reading_steps (
    owner_id uuid NOT NULL, plan_id uuid NOT NULL, position integer NOT NULL,
    state text NOT NULL CHECK (state IN ('pending','sending','done','unknown')),
    result jsonb, updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(owner_id,plan_id,position),
    FOREIGN KEY(owner_id,plan_id) REFERENCES full_reading_plans(owner_id,id) ON DELETE CASCADE
);
CREATE FUNCTION full_reading_delete_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME='portrait_items' THEN
        DELETE FROM full_reading_plans p USING full_reading_items i
        WHERE (p.owner_id,p.id)=(i.owner_id,i.plan_id) AND (i.owner_id,i.item_id)=(OLD.owner_id,OLD.id);
    ELSE
        DELETE FROM full_reading_plans p USING full_reading_sections s
        WHERE (p.owner_id,p.id)=(s.owner_id,s.plan_id) AND (s.owner_id,s.section_id)=(OLD.owner_id,OLD.id);
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER full_reading_item_delete BEFORE DELETE ON portrait_items
FOR EACH ROW EXECUTE FUNCTION full_reading_delete_source();
CREATE TRIGGER full_reading_section_delete BEFORE DELETE ON book_sections
FOR EACH ROW EXECUTE FUNCTION full_reading_delete_source();
CREATE FUNCTION full_reading_delete_derived() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM reading_essays WHERE owner_id=OLD.owner_id AND id=OLD.essay_id;
    DELETE FROM work_runs WHERE owner_id=OLD.owner_id AND id=OLD.run_id;
    DELETE FROM jobs WHERE owner_id=OLD.owner_id AND id=OLD.job_id;
    RETURN OLD;
END $$;
CREATE TRIGGER full_reading_plan_delete AFTER DELETE ON full_reading_plans
FOR EACH ROW EXECUTE FUNCTION full_reading_delete_derived();
CREATE FUNCTION full_reading_delete_for_essay() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM full_reading_plans WHERE owner_id=OLD.owner_id AND essay_id=OLD.id;
    RETURN OLD;
END $$;
CREATE TRIGGER full_reading_essay_delete AFTER DELETE ON reading_essays
FOR EACH ROW EXECUTE FUNCTION full_reading_delete_for_essay();
CREATE TABLE full_reading_discussion_turns (
    id uuid PRIMARY KEY, owner_id uuid NOT NULL, essay_id uuid NOT NULL, thread_id uuid NOT NULL,
    digest text NOT NULL, snapshot jsonb NOT NULL, expires_at timestamptz NOT NULL,
    state text NOT NULL CHECK (state IN ('prepared','sending','ready','unknown','failed')),
    result jsonb, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(owner_id,essay_id) REFERENCES reading_essays(owner_id,id) ON DELETE CASCADE
);
CREATE INDEX full_reading_discussion_thread ON full_reading_discussion_turns(owner_id,thread_id,created_at);
ALTER TABLE privacy_delete_outbox DROP CONSTRAINT privacy_delete_outbox_kind_check;
ALTER TABLE privacy_delete_outbox ADD CONSTRAINT privacy_delete_outbox_kind_check CHECK
    (kind IN ('book','section','portrait','preview','preview_revoke','synthetic_preview','synthetic_revoke',
              'full_plan','full_discussion'));
CREATE FUNCTION privacy_full_reading_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('reader.privacy_reconcile', true) IS DISTINCT FROM 'on' THEN
        INSERT INTO privacy_delete_outbox(transaction_id,owner_id,kind,object_id)
        VALUES (txid_current(),OLD.owner_id,
                CASE WHEN TG_TABLE_NAME='full_reading_plans' THEN 'full_plan' ELSE 'full_discussion' END,OLD.id)
        ON CONFLICT DO NOTHING;
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER privacy_full_plan_delete BEFORE DELETE ON full_reading_plans
FOR EACH ROW EXECUTE FUNCTION privacy_full_reading_delete();
CREATE TRIGGER privacy_full_discussion_delete BEFORE DELETE ON full_reading_discussion_turns
FOR EACH ROW EXECUTE FUNCTION privacy_full_reading_delete();
