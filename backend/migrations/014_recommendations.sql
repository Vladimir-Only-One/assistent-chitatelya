CREATE TABLE recommendation_settings (
    owner_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    use_interests boolean NOT NULL DEFAULT false,
    use_portrait boolean NOT NULL DEFAULT false,
    interest_ids uuid[] NOT NULL DEFAULT '{}',
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE recommendation_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    goal text NOT NULL CHECK (char_length(btrim(goal)) BETWEEN 1 AND 500),
    settings jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id,id)
);

-- Target IDs are retained as opaque identifiers after source deletion.
-- Every read resolves them again under the same owner.
CREATE TABLE recommendation_entries (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL,
    run_id uuid NOT NULL,
    target_kind text NOT NULL CHECK (target_kind IN ('book','knowledge','interest')),
    target_id uuid NOT NULL,
    reasons jsonb NOT NULL CHECK (jsonb_typeof(reasons)='array'),
    score integer NOT NULL CHECK (score > 0),
    UNIQUE (owner_id,id),
    UNIQUE (owner_id,run_id,target_kind,target_id),
    FOREIGN KEY (owner_id,run_id) REFERENCES recommendation_runs(owner_id,id) ON DELETE CASCADE
);
CREATE TABLE recommendation_decisions (
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_kind text NOT NULL CHECK (target_kind IN ('book','knowledge','interest')),
    target_id uuid NOT NULL,
    entry_id uuid NOT NULL,
    state text NOT NULL CHECK (state IN ('saved','rejected','none')),
    reason text NOT NULL DEFAULT '' CHECK (char_length(reason)<=1000),
    version integer NOT NULL CHECK (version > 0),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (owner_id,target_kind,target_id),
    FOREIGN KEY (owner_id,entry_id) REFERENCES recommendation_entries(owner_id,id) ON DELETE CASCADE
);
CREATE INDEX recommendation_runs_owner_idx ON recommendation_runs(owner_id,created_at DESC);
