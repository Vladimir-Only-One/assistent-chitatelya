CREATE TABLE quality_comparisons (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    manifest_sha256 text NOT NULL,
    metadata jsonb,
    neutral_answer text,
    moderate_answer text,
    neutral_answer_sha256 text,
    moderate_answer_sha256 text,
    evaluation jsonb,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz,
    UNIQUE (owner_id, manifest_sha256),
    CHECK ((deleted_at IS NULL AND metadata IS NOT NULL AND neutral_answer IS NOT NULL
        AND moderate_answer IS NOT NULL AND neutral_answer_sha256 IS NOT NULL AND moderate_answer_sha256 IS NOT NULL)
        OR (deleted_at IS NOT NULL AND metadata IS NULL AND neutral_answer IS NULL AND moderate_answer IS NULL
        AND neutral_answer_sha256 IS NULL AND moderate_answer_sha256 IS NULL AND evaluation IS NULL))
);
