ALTER TABLE dialogs ADD COLUMN purpose text NOT NULL DEFAULT 'technical' CHECK (purpose IN ('technical','interview'));

CREATE TABLE interview_sessions (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL,
    mode text NOT NULL CHECK (mode IN ('interview','free')),
    use_portrait boolean NOT NULL,
    goal text CHECK (char_length(goal) <= 300),
    opening text NOT NULL,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused')),
    state jsonb NOT NULL DEFAULT '{}',
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id, id),
    FOREIGN KEY (owner_id, id) REFERENCES dialogs(owner_id, id) ON DELETE CASCADE
);

CREATE INDEX interview_sessions_owner_idx ON interview_sessions (owner_id, updated_at DESC);

CREATE TABLE interview_candidates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL,
    session_id uuid NOT NULL,
    fingerprint text NOT NULL,
    proposal jsonb NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','rejected')),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    result_id uuid,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reviewed_at timestamptz,
    UNIQUE (owner_id, session_id, id),
    UNIQUE (owner_id, session_id, fingerprint),
    FOREIGN KEY (owner_id, session_id) REFERENCES interview_sessions(owner_id, id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, result_id) REFERENCES portrait_items(owner_id, id) ON DELETE SET NULL (result_id)
);

CREATE TABLE interview_candidate_evidence (
    owner_id uuid NOT NULL,
    session_id uuid NOT NULL,
    candidate_id uuid NOT NULL,
    message_id uuid NOT NULL,
    PRIMARY KEY (owner_id, session_id, candidate_id, message_id),
    FOREIGN KEY (owner_id, session_id, candidate_id) REFERENCES interview_candidates(owner_id, session_id, id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, session_id, message_id) REFERENCES messages(owner_id, dialog_id, id) ON DELETE CASCADE
);

ALTER TABLE portrait_history DROP CONSTRAINT portrait_history_action_check;
ALTER TABLE portrait_history ADD CONSTRAINT portrait_history_action_check
    CHECK (action IN ('created','edited','reviewed','link_added','link_removed','related_deleted','interview_source_removed'));

CREATE TABLE portrait_interview_versions (
    owner_id uuid NOT NULL,
    item_id uuid NOT NULL,
    version integer NOT NULL,
    session_id uuid NOT NULL,
    PRIMARY KEY (owner_id, item_id, version, session_id),
    FOREIGN KEY (owner_id, item_id, version) REFERENCES portrait_history(owner_id, item_id, version) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, session_id) REFERENCES interview_sessions(owner_id, id) ON DELETE CASCADE
);

CREATE INDEX portrait_interview_versions_session_idx ON portrait_interview_versions (owner_id, session_id);

CREATE FUNCTION track_portrait_interview_versions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO portrait_interview_versions (owner_id, item_id, version, session_id)
        SELECT NEW.owner_id, NEW.item_id, NEW.version, previous.session_id
        FROM portrait_interview_versions previous
        WHERE previous.owner_id = NEW.owner_id AND previous.item_id = NEW.item_id
            AND previous.version = (SELECT max(h.version) FROM portrait_history h
                WHERE h.owner_id = NEW.owner_id AND h.item_id = NEW.item_id AND h.version < NEW.version)
        ON CONFLICT DO NOTHING;
    INSERT INTO portrait_interview_versions (owner_id, item_id, version, session_id)
        SELECT NEW.owner_id, NEW.item_id, NEW.version, s.id
        FROM jsonb_array_elements(NEW.current->'sources') AS source
        JOIN interview_sessions s ON s.owner_id = NEW.owner_id AND s.id::text = source->>'dialog_id'
        ON CONFLICT DO NOTHING;
    RETURN NEW;
END;
$$;

CREATE TRIGGER portrait_history_interview_provenance AFTER INSERT ON portrait_history
    FOR EACH ROW EXECUTE FUNCTION track_portrait_interview_versions();
