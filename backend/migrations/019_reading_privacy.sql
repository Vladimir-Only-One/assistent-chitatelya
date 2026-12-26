CREATE TABLE reading_privacy_demos (
    owner_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE reading_privacy_sources (
    owner_id uuid NOT NULL REFERENCES reading_privacy_demos(owner_id) ON DELETE CASCADE,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    kind text NOT NULL CHECK (kind IN ('book','portrait','private')),
    status text NOT NULL CHECK (status IN ('current','archived','rejected')),
    origin text NOT NULL CHECK (origin IN ('book','direct_statement','hypothesis','private')),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    content jsonb NOT NULL,
    PRIMARY KEY (owner_id,id)
);
CREATE TABLE reading_privacy_previews (
    owner_id uuid NOT NULL REFERENCES reading_privacy_demos(owner_id) ON DELETE CASCADE,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    selection jsonb NOT NULL,
    digest text NOT NULL,
    policy_version text NOT NULL,
    price_version text,
    expires_at timestamptz NOT NULL,
    state text NOT NULL CHECK (state IN ('prepared','confirmed','revoked')),
    confirmed_at timestamptz,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_id,id)
);
CREATE TABLE reading_privacy_preview_sources (
    owner_id uuid NOT NULL,
    preview_id uuid NOT NULL,
    source_id uuid NOT NULL,
    PRIMARY KEY (owner_id,preview_id,source_id),
    FOREIGN KEY (owner_id,preview_id) REFERENCES reading_privacy_previews(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,source_id) REFERENCES reading_privacy_sources(owner_id,id) ON DELETE CASCADE
);
