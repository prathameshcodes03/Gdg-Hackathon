-- Agent schema — owned by the AI pipeline.
-- Calls, turns, tool audit trail, knowledge base, and the cost table that
-- powers "cost per successfully resolved call".

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS calls (
    id            text PRIMARY KEY,              -- LiveKit room name / call id
    room_name     text,
    started_at    timestamptz NOT NULL DEFAULT now(),
    ended_at      timestamptz,
    outcome       text NOT NULL DEFAULT 'in_progress'
                  CHECK (outcome IN ('in_progress', 'resolved', 'transferred',
                                     'failed', 'abandoned')),
    resolved      boolean NOT NULL DEFAULT false, -- backend-verified, no transfer
    transferred   boolean NOT NULL DEFAULT false,
    cost_inr      numeric(12, 4) NOT NULL DEFAULT 0,
    summary       text
);

CREATE TABLE IF NOT EXISTS turns (
    id             bigserial PRIMARY KEY,
    call_id        text NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
    turn_index     int NOT NULL,
    role           text NOT NULL CHECK (role IN ('user', 'agent', 'system')),
    text           text,
    stt_final_ms   int,
    llm_ttft_ms    int,
    llm_total_ms   int,
    tts_ttfb_ms    int,
    audio_ms       int,
    tokens_in      int,
    tokens_out     int,
    chars_spoken   int,
    cost_inr       numeric(12, 6) NOT NULL DEFAULT 0,
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (call_id, turn_index, role)
);

ALTER TABLE turns ADD COLUMN IF NOT EXISTS e2e_latency_ms int;
ALTER TABLE calls
    ADD COLUMN IF NOT EXISTS stt_audio_ms int,
    ADD COLUMN IF NOT EXISTS llm_input_tokens int,
    ADD COLUMN IF NOT EXISTS llm_cached_input_tokens int,
    ADD COLUMN IF NOT EXISTS llm_output_tokens int,
    ADD COLUMN IF NOT EXISTS tts_chars int;

CREATE TABLE IF NOT EXISTS tool_events (
    id          bigserial PRIMARY KEY,
    call_id     text NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
    tool_name   text NOT NULL,
    args        jsonb NOT NULL DEFAULT '{}'::jsonb,
    result      jsonb,
    status      text NOT NULL CHECK (status IN ('ok', 'error', 'timeout', 'blocked')),
    latency_ms  int,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS tool_events_call ON tool_events (call_id, created_at);

CREATE TABLE IF NOT EXISTS kb_chunks (
    id          bigserial PRIMARY KEY,
    source      text NOT NULL,
    chunk_index int NOT NULL,
    content     text NOT NULL,
    embedding   vector(768) NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source, chunk_index)
);

CREATE INDEX IF NOT EXISTS kb_chunks_embedding_idx
    ON kb_chunks USING hnsw (embedding vector_cosine_ops);

-- Short-lived cache for search_knowledge. The agent hashes the normalized
-- query, top_k, and KB/embedding version into query_hash, so a re-ingest can
-- invalidate every entry with a single DELETE. Expired rows are treated as
-- misses and removed opportunistically.
CREATE TABLE IF NOT EXISTS kb_query_cache (
    query_hash       text PRIMARY KEY,
    normalized_query text NOT NULL,
    top_k            int NOT NULL,
    results          jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at       timestamptz NOT NULL DEFAULT now(),
    expires_at       timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS kb_query_cache_expires_at_idx
    ON kb_query_cache (expires_at);

-- Prices are configuration, not code. Update when a provider changes rates.
CREATE TABLE IF NOT EXISTS prices (
    key       text PRIMARY KEY,
    unit      text NOT NULL,
    price_inr numeric(12, 6) NOT NULL,
    note      text
);

INSERT INTO prices (key, unit, price_inr, note) VALUES
    ('sarvam.stt',        'per_minute', 0.49,  'Saaras v4 pay-as-you-go'),
    ('sarvam.tts',        'per_char',   0.002, 'Bulbul v4 Flash pay-as-you-go'),
    ('sarvam.input',      'per_1m_tokens', 10.0, 'Sarvam 105B Conversations, introductory through 2026'),
    ('sarvam.cached',     'per_1m_tokens', 0.25, 'Sarvam 105B Conversations, introductory through 2026'),
    ('sarvam.output',     'per_1m_tokens', 25.0, 'Sarvam 105B Conversations, introductory through 2026'),
    ('gemini.input',      'per_1m_tokens', 63.0,  'gemini-3.8-flash, approx INR at 84/USD'),
    ('gemini.output',     'per_1m_tokens', 315.0, 'gemini-3.8-flash, approx INR at 84/USD'),
    ('livekit.agent',     'per_minute', 0.0,   'Free tier: 1,000 agent minutes/month')
ON CONFLICT (key) DO UPDATE SET
    unit = EXCLUDED.unit,
    price_inr = EXCLUDED.price_inr,
    note = EXCLUDED.note;

-- Demo helper: delete a call and everything derived from it.
CREATE OR REPLACE FUNCTION delete_call(p_call_id text) RETURNS void AS $$
BEGIN
    DELETE FROM calls WHERE id = p_call_id;
END;
$$ LANGUAGE plpgsql;
