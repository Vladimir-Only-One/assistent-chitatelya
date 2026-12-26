CREATE TABLE discussion_links (
    owner_id uuid NOT NULL,
    session_id uuid NOT NULL,
    request_key uuid NOT NULL,
    essay_id uuid NOT NULL,
    essay_version integer NOT NULL DEFAULT 1 CHECK (essay_version = 1),
    paragraph integer NOT NULL CHECK (paragraph >= 0),
    note_index integer CHECK (note_index >= 0),
    chunk_id uuid NOT NULL,
    PRIMARY KEY (owner_id, session_id),
    UNIQUE (owner_id, request_key),
    FOREIGN KEY (owner_id, session_id) REFERENCES interview_sessions(owner_id, id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, essay_id) REFERENCES reading_essays(owner_id, id) ON DELETE CASCADE
);
CREATE INDEX discussion_links_essay_idx ON discussion_links(owner_id, essay_id);

CREATE TABLE reading_reflections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL,
    request_key uuid NOT NULL,
    essay_id uuid NOT NULL,
    essay_version integer NOT NULL DEFAULT 1 CHECK (essay_version = 1),
    session_id uuid,
    paragraph integer NOT NULL CHECK (paragraph >= 0),
    note_index integer CHECK (note_index >= 0),
    chunk_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('question','reflection')),
    content text NOT NULL CHECK (char_length(content) BETWEEN 1 AND 1200),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed')),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id, request_key),
    FOREIGN KEY (owner_id, essay_id) REFERENCES reading_essays(owner_id, id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, session_id) REFERENCES interview_sessions(owner_id, id) ON DELETE CASCADE
);
CREATE INDEX reading_reflections_owner_idx ON reading_reflections(owner_id, status, updated_at DESC);
