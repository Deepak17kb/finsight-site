-- 012_agents_audit.sql
-- Phase 5: the answer audit trail, and a LOGIN role of its own for the Quant Agent.

-- One row per answer: everything needed to see why FinSight said what it said, and to replay it
-- (finsight/audit/trail.py). JSON columns hold the Pydantic models of finsight/agents/schemas.py.
CREATE TABLE IF NOT EXISTS answer_audit (
    answer_id      BIGSERIAL PRIMARY KEY,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    replay_of      BIGINT REFERENCES answer_audit(answer_id) ON DELETE SET NULL,
    question       TEXT NOT NULL,
    as_of          DATE,
    status         TEXT NOT NULL CHECK (status IN ('answered', 'partial', 'refused')),
    refusal_reason TEXT,
    final_text     TEXT NOT NULL,
    plan           JSONB NOT NULL,          -- companies, coverage split, intents, tasks, abstentions
    evidence       JSONB NOT NULL,          -- every tool output the Writer saw (SQL text and rows, pages, engine output)
    tool_calls     JSONB NOT NULL,          -- agent, tool, input, seconds, error
    llm_calls      JSONB NOT NULL,          -- step, provider, model, seconds, cached, characters in and out
    drafts         JSONB NOT NULL,          -- every draft and the Verifier's verdict on it
    documents      JSONB NOT NULL,          -- documents read: path and SHA-256
    chunk_ids      INTEGER[] NOT NULL DEFAULT '{}',
    versions       JSONB NOT NULL,          -- prompt, chunker, reranker, rules versions; git commit
    settings       JSONB NOT NULL           -- retrieval config and model routing used
);
CREATE INDEX IF NOT EXISTS answer_audit_created_idx ON answer_audit (created_at DESC);

-- The application connects as a superuser. Generated SQL already runs under SET LOCAL ROLE finsight_quant
-- (migration 010); this role lets the Quant Agent open its own connection that can never be more than that.
-- It is created without a password (cannot log in) until scripts/setup_quant_login.py sets one from .env.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'finsight_quant_login') THEN
        CREATE ROLE finsight_quant_login LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION INHERIT
            CONNECTION LIMIT 5 IN ROLE finsight_quant;
    END IF;
END $$;
ALTER ROLE finsight_quant_login SET statement_timeout = '5s';
ALTER ROLE finsight_quant_login SET default_transaction_read_only = on;
ALTER ROLE finsight_quant_login SET search_path = quant;
