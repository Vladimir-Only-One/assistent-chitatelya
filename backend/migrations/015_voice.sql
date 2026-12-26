CREATE TABLE voice_settings (
    owner_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    enabled boolean NOT NULL DEFAULT false,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0)
);
CREATE TABLE voice_usage (
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day date NOT NULL,
    requests integer NOT NULL DEFAULT 0 CHECK (requests >= 0),
    cost numeric(12,6) NOT NULL DEFAULT 0 CHECK (cost >= 0),
    PRIMARY KEY (owner_id,day)
);
CREATE TABLE voice_clips (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id uuid NOT NULL,
    audio bytea NOT NULL,
    duration_ms integer NOT NULL CHECK (duration_ms > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    FOREIGN KEY (owner_id,session_id) REFERENCES interview_sessions(owner_id,id) ON DELETE CASCADE
);
CREATE INDEX voice_clips_expiry_idx ON voice_clips(expires_at);
