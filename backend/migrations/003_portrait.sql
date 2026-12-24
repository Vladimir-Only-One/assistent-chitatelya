CREATE TABLE portrait_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('belief', 'reasoning', 'life_context', 'open_question')),
    content text NOT NULL CHECK (char_length(content) BETWEEN 1 AND 1200),
    origin text NOT NULL CHECK (origin IN ('direct_statement', 'observation', 'hypothesis')),
    actuality text NOT NULL CHECK (actuality IN ('current', 'past', 'uncertain')),
    confirmation text NOT NULL DEFAULT 'unconfirmed' CHECK (confirmation IN ('unconfirmed', 'confirmed', 'rejected')),
    reviewed_at timestamptz,
    arguments text CHECK (char_length(arguments) <= 500),
    conditions text CHECK (char_length(conditions) <= 500),
    valid_from date,
    valid_until date,
    topic_id uuid REFERENCES interest_topics(id) ON DELETE SET NULL,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id, id),
    CHECK (valid_until >= valid_from),
    CHECK (origin = 'hypothesis' OR confirmation = 'unconfirmed'),
    CHECK (confirmation = 'unconfirmed' OR reviewed_at IS NOT NULL)
);

CREATE INDEX portrait_items_owner_updated_idx ON portrait_items (owner_id, updated_at DESC);
CREATE INDEX portrait_items_topic_idx ON portrait_items (topic_id);

CREATE TABLE portrait_sources (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('manual', 'message')),
    text text CHECK (char_length(text) BETWEEN 1 AND 400),
    occurred_on date NOT NULL,
    dialog_id uuid,
    message_id uuid,
    UNIQUE (owner_id, id),
    FOREIGN KEY (owner_id, dialog_id, message_id) REFERENCES messages(owner_id, dialog_id, id)
        ON DELETE SET NULL (dialog_id, message_id),
    CHECK ((dialog_id IS NULL) = (message_id IS NULL)),
    CHECK ((kind = 'manual') = (text IS NOT NULL)),
    CHECK (kind <> 'manual' OR message_id IS NULL)
);

CREATE TABLE portrait_item_sources (
    owner_id uuid NOT NULL,
    item_id uuid NOT NULL,
    source_id uuid NOT NULL,
    position integer NOT NULL CHECK (position BETWEEN 0 AND 2),
    PRIMARY KEY (owner_id, item_id, source_id),
    UNIQUE (owner_id, item_id, position),
    FOREIGN KEY (owner_id, item_id) REFERENCES portrait_items(owner_id, id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, source_id) REFERENCES portrait_sources(owner_id, id) ON DELETE CASCADE
);

CREATE INDEX portrait_item_sources_source_idx ON portrait_item_sources (owner_id, source_id);

CREATE TABLE portrait_links (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL,
    from_id uuid NOT NULL,
    to_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('supports', 'tension', 'clarifies')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (owner_id, from_id) REFERENCES portrait_items(owner_id, id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, to_id) REFERENCES portrait_items(owner_id, id) ON DELETE CASCADE,
    CHECK (from_id <> to_id)
);

CREATE UNIQUE INDEX portrait_link_pair_idx ON portrait_links (owner_id, LEAST(from_id, to_id), GREATEST(from_id, to_id), kind);
CREATE INDEX portrait_link_from_idx ON portrait_links (owner_id, from_id);
CREATE INDEX portrait_link_to_idx ON portrait_links (owner_id, to_id);

CREATE TABLE portrait_history (
    owner_id uuid NOT NULL,
    item_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    actor_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action text NOT NULL CHECK (action IN ('created', 'edited', 'reviewed', 'link_added', 'link_removed', 'related_deleted')),
    reason text CHECK (char_length(reason) <= 240),
    previous jsonb,
    current jsonb NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (owner_id, item_id, version),
    FOREIGN KEY (owner_id, item_id) REFERENCES portrait_items(owner_id, id) ON DELETE CASCADE,
    CHECK (actor_id = owner_id)
);
