ALTER TABLE jobs DROP CONSTRAINT jobs_type_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_type_check CHECK (type IN ('demo','book'));

CREATE TABLE books (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES users(id),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 300),
    author text NOT NULL CHECK (char_length(author) BETWEEN 1 AND 300),
    edition text CHECK (char_length(edition) <= 300),
    language text CHECK (char_length(language) <= 40),
    format text NOT NULL CHECK (format IN ('txt','epub','pdf')),
    original_name text NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes > 0),
    sha256 text NOT NULL CHECK (char_length(sha256) = 64),
    storage_key uuid NOT NULL UNIQUE,
    source_metadata jsonb NOT NULL DEFAULT '{}',
    status text NOT NULL CHECK (status IN ('queued','processing','ready','failed','deleting','delete_failed')),
    error_code text,
    version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    processed_at timestamptz,
    UNIQUE (owner_id, id),
    UNIQUE (owner_id, sha256)
);

CREATE TABLE book_sections (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL,
    book_id uuid NOT NULL,
    position integer NOT NULL CHECK (position >= 0),
    heading text,
    page_number integer CHECK (page_number > 0),
    content text NOT NULL,
    UNIQUE (owner_id, book_id, position),
    FOREIGN KEY (owner_id, book_id) REFERENCES books(owner_id, id) ON DELETE CASCADE
);

CREATE TABLE book_jobs (
    owner_id uuid NOT NULL,
    book_id uuid NOT NULL,
    job_id uuid NOT NULL UNIQUE,
    PRIMARY KEY (owner_id, book_id, job_id),
    FOREIGN KEY (owner_id, book_id) REFERENCES books(owner_id, id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, job_id) REFERENCES jobs(owner_id, id) ON DELETE CASCADE
);

CREATE INDEX books_owner_updated_idx ON books (owner_id, updated_at DESC);
