CREATE TABLE external_searches (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    query text NOT NULL CHECK (char_length(btrim(query)) BETWEEN 1 AND 500),
    provider text NOT NULL,
    book_id uuid,
    question_id uuid,
    status text NOT NULL CHECK (status IN ('pending','cancelled','running','succeeded','failed','limited','expired')),
    estimated_cost numeric(12,6) NOT NULL DEFAULT 0 CHECK (estimated_cost >= 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    started_at timestamptz,
    completed_at timestamptz,
    UNIQUE (owner_id,id),
    FOREIGN KEY (owner_id,book_id) REFERENCES books(owner_id,id) ON DELETE SET NULL (book_id),
    FOREIGN KEY (owner_id,question_id) REFERENCES knowledge_nodes(owner_id,id) ON DELETE SET NULL (question_id)
);
CREATE INDEX external_search_budget_idx ON external_searches(owner_id,started_at) WHERE started_at IS NOT NULL;

CREATE TABLE external_materials (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL,
    search_id uuid NOT NULL,
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 500),
    author text CHECK (char_length(author) <= 300),
    url text NOT NULL CHECK (char_length(url) <= 2000),
    excerpt text NOT NULL CHECK (char_length(excerpt) <= 1500),
    limitations text NOT NULL DEFAULT '' CHECK (char_length(limitations) <= 1000),
    fixture boolean NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    state text NOT NULL DEFAULT 'new' CHECK (state IN ('new','saved','rejected')),
    verification text NOT NULL DEFAULT 'unverified' CHECK (verification IN ('unverified','user_reviewed')),
    note text NOT NULL DEFAULT '' CHECK (char_length(note) <= 2000),
    book_id uuid,
    question_id uuid,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id,search_id,url),
    FOREIGN KEY (owner_id,search_id) REFERENCES external_searches(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,book_id) REFERENCES books(owner_id,id) ON DELETE SET NULL (book_id),
    FOREIGN KEY (owner_id,question_id) REFERENCES knowledge_nodes(owner_id,id) ON DELETE SET NULL (question_id)
);
