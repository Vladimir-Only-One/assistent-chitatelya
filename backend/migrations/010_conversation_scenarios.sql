ALTER TABLE interview_sessions ADD COLUMN scenario text NOT NULL DEFAULT 'general'
    CHECK (scenario IN ('general','inquiry','argument','debate'));
ALTER TABLE interview_sessions ADD CONSTRAINT interview_scenario_mode_check
    CHECK (mode = 'free' OR scenario = 'general');
ALTER TABLE interview_sessions ADD COLUMN creation_key uuid, ADD COLUMN creation_hash text,
    ADD CONSTRAINT interview_creation_key_pair CHECK ((creation_key IS NULL) = (creation_hash IS NULL)),
    ADD CONSTRAINT interview_creation_key_unique UNIQUE (owner_id,creation_key);

CREATE TABLE interview_scenario_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL,
    session_id uuid NOT NULL,
    request_key uuid NOT NULL,
    scenario text NOT NULL CHECK (scenario IN ('general','inquiry','argument','debate')),
    goal text CHECK (char_length(goal) <= 300),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id,session_id,request_key),
    FOREIGN KEY (owner_id,session_id) REFERENCES interview_sessions(owner_id,id) ON DELETE CASCADE
);
INSERT INTO interview_scenario_events (owner_id,session_id,request_key,scenario,goal,created_at)
    SELECT owner_id,id,gen_random_uuid(),'general',goal,created_at FROM interview_sessions WHERE mode='free';

CREATE TABLE interview_reflections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL,
    session_id uuid NOT NULL,
    request_key uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('question','reflection')),
    content text NOT NULL CHECK (char_length(content) BETWEEN 1 AND 1200),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id,session_id,request_key),
    FOREIGN KEY (owner_id,session_id) REFERENCES interview_sessions(owner_id,id) ON DELETE CASCADE
);
