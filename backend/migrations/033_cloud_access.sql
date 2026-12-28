CREATE TABLE cloud_sessions (
    token_hash bytea PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    credential_fingerprint bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE INDEX cloud_sessions_expiry_idx ON cloud_sessions(expires_at);

CREATE TABLE cloud_login_limits (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    failures integer NOT NULL CHECK (failures >= 0),
    window_start timestamptz NOT NULL
);
