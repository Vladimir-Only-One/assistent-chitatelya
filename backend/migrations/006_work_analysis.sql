ALTER TABLE jobs DROP CONSTRAINT jobs_type_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_type_check CHECK (type IN ('demo','book','work'));

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
        BEGIN
            CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
        EXCEPTION WHEN insufficient_privilege OR undefined_file THEN
            RAISE NOTICE 'pgvector unavailable; using exact array search';
        END;
    END IF;
END $$;

ALTER TABLE book_sections ADD CONSTRAINT book_sections_owner_book_id_key UNIQUE (owner_id, book_id, id);

CREATE TABLE work_runs (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL,
    book_id uuid NOT NULL,
    version integer NOT NULL,
    text_hash text NOT NULL,
    config_hash text NOT NULL,
    settings jsonb NOT NULL,
    status text NOT NULL CHECK (status IN ('queued','running','failed','ready')),
    phase text NOT NULL CHECK (phase IN ('split','index','analyze','verify','complete')),
    error_code text,
    requests integer NOT NULL DEFAULT 0,
    result jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id, book_id, version),
    UNIQUE (owner_id, book_id, id),
    FOREIGN KEY (owner_id, book_id) REFERENCES books(owner_id, id) ON DELETE CASCADE
);

CREATE TABLE work_chunks (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL,
    book_id uuid NOT NULL,
    run_id uuid NOT NULL,
    section_id uuid NOT NULL,
    position integer NOT NULL,
    start_char integer NOT NULL,
    end_char integer NOT NULL CHECK (end_char > start_char),
    content text NOT NULL,
    embedding double precision[],
    analysis jsonb,
    UNIQUE (owner_id, run_id, position),
    UNIQUE (owner_id, run_id, id),
    FOREIGN KEY (owner_id, book_id, run_id) REFERENCES work_runs(owner_id, book_id, id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, book_id, section_id) REFERENCES book_sections(owner_id, book_id, id) ON DELETE CASCADE
);

DO $$
BEGIN
    IF to_regtype('public.vector') IS NOT NULL THEN
        EXECUTE 'ALTER TABLE work_chunks ADD COLUMN embedding_vector public.vector';
    END IF;
END $$;

CREATE INDEX work_chunks_run_idx ON work_chunks (owner_id, run_id, position);
