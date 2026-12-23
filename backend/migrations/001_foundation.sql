CREATE TABLE users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    username text UNIQUE NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO users (username) VALUES ('local-test');

CREATE TABLE request_budgets (
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('chat', 'jobs', 'dialogs')),
    window_start timestamptz NOT NULL,
    used integer NOT NULL CHECK (used > 0),
    PRIMARY KEY (owner_id, kind)
);

CREATE TABLE dialogs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES users(id),
    title text NOT NULL DEFAULT 'Тестовый диалог',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (owner_id, id)
);

CREATE INDEX dialogs_owner_updated_idx ON dialogs (owner_id, updated_at DESC);

CREATE TABLE messages (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    dialog_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('user', 'assistant')),
    content text NOT NULL CHECK (char_length(content) > 0),
    turn integer NOT NULL CHECK (turn > 0),
    operation_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (owner_id, dialog_id, id),
    UNIQUE (owner_id, dialog_id, turn, role),
    FOREIGN KEY (owner_id, dialog_id) REFERENCES dialogs(owner_id, id) ON DELETE CASCADE,
    CHECK ((role = 'assistant') = (operation_id IS NOT NULL))
);

CREATE TABLE llm_operations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    request_key uuid NOT NULL,
    correlation_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    dialog_id uuid NOT NULL,
    message_id uuid NOT NULL,
    retry_of uuid,
    model text,
    status text NOT NULL CHECK (status IN ('pending', 'succeeded', 'failed')),
    error_code text,
    input_tokens integer CHECK (input_tokens >= 0),
    output_tokens integer CHECK (output_tokens >= 0),
    total_tokens integer CHECK (total_tokens >= 0),
    duration_ms integer CHECK (duration_ms >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    UNIQUE (owner_id, request_key),
    UNIQUE (owner_id, dialog_id, id),
    UNIQUE (owner_id, dialog_id, message_id, id),
    FOREIGN KEY (owner_id, dialog_id, message_id)
        REFERENCES messages(owner_id, dialog_id, id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id, dialog_id, message_id, retry_of)
        REFERENCES llm_operations(owner_id, dialog_id, message_id, id) ON DELETE CASCADE,
    CHECK ((status = 'failed') = (error_code IS NOT NULL)),
    CHECK ((status = 'pending') = (finished_at IS NULL))
);

ALTER TABLE messages ADD CONSTRAINT assistant_operation_fkey
    FOREIGN KEY (owner_id, dialog_id, operation_id)
    REFERENCES llm_operations(owner_id, dialog_id, id) ON DELETE CASCADE;

CREATE UNIQUE INDEX llm_one_pending_idx ON llm_operations (owner_id, dialog_id) WHERE status = 'pending';
CREATE INDEX llm_operations_owner_created_idx ON llm_operations (owner_id, created_at DESC);

CREATE TABLE jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES users(id),
    request_key uuid NOT NULL,
    type text NOT NULL CHECK (type = 'demo'),
    params jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
    attempts integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL CHECK (max_attempts >= 2),
    progress integer NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 3),
    checkpoint jsonb NOT NULL DEFAULT '{}',
    lease_id uuid,
    lease_expires_at timestamptz,
    error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (owner_id, id),
    UNIQUE (owner_id, request_key),
    CHECK (attempts BETWEEN 0 AND max_attempts),
    CHECK ((status = 'running') = (lease_id IS NOT NULL)),
    CHECK ((lease_id IS NULL) = (lease_expires_at IS NULL)),
    CHECK ((status = 'succeeded') = (progress = 3)),
    CHECK ((status = 'failed') = (error_code IS NOT NULL))
);

CREATE INDEX jobs_owner_created_idx ON jobs (owner_id, created_at DESC);
CREATE INDEX jobs_claim_idx ON jobs (created_at, id) WHERE status IN ('queued', 'running');

CREATE TABLE job_results (
    job_id uuid PRIMARY KEY,
    owner_id uuid NOT NULL,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (owner_id, job_id) REFERENCES jobs(owner_id, id) ON DELETE CASCADE
);

CREATE TABLE worker_heartbeats (
    worker_id uuid PRIMARY KEY,
    seen_at timestamptz NOT NULL
);
