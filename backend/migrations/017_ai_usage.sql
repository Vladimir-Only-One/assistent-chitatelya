CREATE TABLE ai_usage (
    id uuid PRIMARY KEY,
    pilot_id text NOT NULL,
    operation text NOT NULL,
    model text NOT NULL,
    policy_version text NOT NULL,
    price_version text NOT NULL,
    payload_hash text NOT NULL,
    status text NOT NULL CHECK (status IN ('reserved', 'succeeded', 'unknown', 'cancelled')),
    reserved_usd numeric(24,12) NOT NULL CHECK (reserved_usd >= 0),
    accounted_usd numeric(24,12) NOT NULL CHECK (accounted_usd >= 0),
    input_tokens integer,
    output_tokens integer,
    cached_tokens integer,
    retry_authorized boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ai_usage_pilot_idx ON ai_usage (pilot_id, created_at);
CREATE INDEX ai_usage_payload_idx ON ai_usage (pilot_id, payload_hash);
