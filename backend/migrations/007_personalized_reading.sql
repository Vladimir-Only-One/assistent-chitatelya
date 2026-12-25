ALTER TABLE jobs DROP CONSTRAINT jobs_type_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_type_check CHECK (type IN ('demo','book','work','essay'));

CREATE TABLE reading_essays (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    book_id uuid NOT NULL,
    run_id uuid NOT NULL,
    job_id uuid NOT NULL UNIQUE,
    request_key uuid NOT NULL,
    request_hash text NOT NULL,
    settings jsonb NOT NULL,
    status text NOT NULL CHECK (status IN ('queued','running','failed','ready')),
    phase text NOT NULL CHECK (phase IN ('context','generate','verify','complete')),
    error_code text,
    generation_attempts integer NOT NULL DEFAULT 0 CHECK (generation_attempts BETWEEN 0 AND 2),
    draft jsonb,
    result jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id, id),
    UNIQUE (owner_id, request_key),
    FOREIGN KEY (owner_id, book_id, run_id) REFERENCES work_runs(owner_id, book_id, id) ON DELETE CASCADE
);
CREATE INDEX reading_essays_book_idx ON reading_essays(owner_id,book_id,created_at DESC);

CREATE TABLE reading_context (
    owner_id uuid NOT NULL,
    essay_id uuid NOT NULL,
    item_id uuid NOT NULL,
    item_version integer NOT NULL,
    snapshot jsonb NOT NULL,
    PRIMARY KEY (owner_id,essay_id,item_id),
    FOREIGN KEY (owner_id,essay_id) REFERENCES reading_essays(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,item_id) REFERENCES portrait_items(owner_id,id) ON DELETE CASCADE
);

CREATE FUNCTION reading_delete_for_portrait() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM reading_essays e USING reading_context c
    WHERE (e.owner_id,e.id)=(c.owner_id,c.essay_id)
      AND (c.owner_id,c.item_id)=(OLD.owner_id,OLD.id);
    RETURN OLD;
END $$;
CREATE TRIGGER reading_portrait_delete BEFORE DELETE ON portrait_items
FOR EACH ROW EXECUTE FUNCTION reading_delete_for_portrait();

CREATE FUNCTION reading_delete_job() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM jobs WHERE owner_id=OLD.owner_id AND id=OLD.job_id AND type='essay';
    RETURN OLD;
END $$;
CREATE TRIGGER reading_essay_delete AFTER DELETE ON reading_essays
FOR EACH ROW EXECUTE FUNCTION reading_delete_job();
