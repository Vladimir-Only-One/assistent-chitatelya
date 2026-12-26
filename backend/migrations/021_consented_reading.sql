CREATE TABLE reading_consent_books (
    owner_id uuid NOT NULL,
    source_id uuid NOT NULL,
    book_id uuid NOT NULL,
    PRIMARY KEY (owner_id, source_id),
    UNIQUE (owner_id, book_id),
    FOREIGN KEY (owner_id, source_id) REFERENCES reading_privacy_sources(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, book_id) REFERENCES books(owner_id,id) ON DELETE CASCADE
);

CREATE TABLE reading_consent_runs (
    owner_id uuid NOT NULL,
    preview_id uuid NOT NULL,
    essay_id uuid NOT NULL,
    request_key uuid NOT NULL,
    request_hash text NOT NULL,
    digest text NOT NULL,
    snapshot jsonb NOT NULL,
    PRIMARY KEY (owner_id, preview_id),
    UNIQUE (owner_id, essay_id),
    UNIQUE (owner_id, request_key),
    FOREIGN KEY (owner_id, preview_id) REFERENCES reading_privacy_previews(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, essay_id) REFERENCES reading_essays(owner_id,id) ON DELETE CASCADE
);

-- Removing a consent snapshot also removes its derived reading and queued job.
CREATE FUNCTION reading_consent_delete_essay() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM reading_essays WHERE owner_id=OLD.owner_id AND id=OLD.essay_id;
    RETURN OLD;
END $$;
CREATE TRIGGER reading_consent_run_delete AFTER DELETE ON reading_consent_runs
FOR EACH ROW EXECUTE FUNCTION reading_consent_delete_essay();
