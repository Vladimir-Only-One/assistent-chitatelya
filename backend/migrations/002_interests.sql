CREATE TABLE interest_topics (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid REFERENCES users(id) ON DELETE CASCADE,
    parent_id uuid REFERENCES interest_topics(id) ON DELETE NO ACTION,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
    name_key text NOT NULL CHECK (name_key <> ''),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE NULLS NOT DISTINCT (owner_id, parent_id, name_key),
    CHECK (parent_id IS DISTINCT FROM id)
);

CREATE INDEX interest_topics_parent_idx ON interest_topics (parent_id);

INSERT INTO interest_topics (id, name, name_key) VALUES
    ('b41bb004-401c-4461-a481-000000000001', 'Литература', 'литература'),
    ('b41bb004-401c-4461-a481-000000000002', 'Философия', 'философия'),
    ('b41bb004-401c-4461-a481-000000000003', 'Психология', 'психология'),
    ('b41bb004-401c-4461-a481-000000000004', 'История', 'история'),
    ('b41bb004-401c-4461-a481-000000000005', 'Искусство', 'искусство'),
    ('b41bb004-401c-4461-a481-000000000006', 'Религия', 'религия'),
    ('b41bb004-401c-4461-a481-000000000007', 'Наука', 'наука'),
    ('b41bb004-401c-4461-a481-000000000008', 'Технологии', 'технологии'),
    ('b41bb004-401c-4461-a481-000000000009', 'Общество', 'общество'),
    ('b41bb004-401c-4461-a481-000000000010', 'Экономика', 'экономика'),
    ('b41bb004-401c-4461-a481-000000000011', 'Природа', 'природа'),
    ('b41bb004-401c-4461-a481-000000000012', 'Медицина', 'медицина')
ON CONFLICT DO NOTHING;

CREATE TABLE interest_preferences (
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    topic_id uuid NOT NULL REFERENCES interest_topics(id) ON DELETE CASCADE,
    status text NOT NULL CHECK (status IN (
        'unexplored', 'sustained', 'situational', 'potential', 'not_interested', 'do_not_discuss'
    )),
    motives text[] NOT NULL CHECK (cardinality(motives) <= 10),
    note text CHECK (char_length(note) <= 2000),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_id, topic_id)
);

CREATE TABLE interest_history (
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    topic_id uuid NOT NULL REFERENCES interest_topics(id) ON DELETE CASCADE,
    version integer NOT NULL CHECK (version > 0),
    kind text NOT NULL CHECK (kind IN ('topic_created', 'topic_updated', 'preference_saved', 'preference_reset')),
    previous jsonb,
    current jsonb,
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (owner_id, topic_id, version)
);
