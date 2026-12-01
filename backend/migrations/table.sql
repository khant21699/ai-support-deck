-- Support Desk: all tables. This file is the single source of truth for the database.
--
--   python -m scripts.migrate                                          (or: make migrate)
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/table.sql    (same thing, without Python)
--
-- Safe to run more than once. To change the schema, add the change at the bottom of this file in a form
-- that can run again, for example:  ALTER TABLE tickets ADD COLUMN IF NOT EXISTS channel VARCHAR;
--
-- The embedding column holds 768 numbers. For an embedding model with a different size, set EMBED_DIM:
-- scripts.migrate uses it on a new database, and `make reindex` resizes the column on an existing one.

BEGIN;

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS users (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email         VARCHAR(255) NOT NULL,                     -- stored in lower case
    password_hash VARCHAR NOT NULL,                          -- bcrypt
    role          VARCHAR NOT NULL DEFAULT 'agent',          -- admin | agent
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users (email);

CREATE TABLE IF NOT EXISTS tickets (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    subject           VARCHAR(300) NOT NULL,
    body              VARCHAR NOT NULL,
    customer_email    VARCHAR(255) NOT NULL,
    status            VARCHAR NOT NULL DEFAULT 'new',        -- new | open | resolved
    ai_status         VARCHAR NOT NULL DEFAULT 'pending',    -- pending | done | failed
    category          VARCHAR,
    priority          VARCHAR,
    sentiment         VARCHAR,
    assignee_id       UUID REFERENCES users (id),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    first_response_at TIMESTAMPTZ,
    resolved_at       TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_tickets_category ON tickets (category);
CREATE INDEX IF NOT EXISTS ix_tickets_created_at ON tickets (created_at);
CREATE INDEX IF NOT EXISTS ix_tickets_priority ON tickets (priority);
CREATE INDEX IF NOT EXISTS ix_tickets_status ON tickets (status);

CREATE TABLE IF NOT EXISTS messages (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id   UUID NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
    author_type VARCHAR NOT NULL,                            -- customer | agent
    body        VARCHAR NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_messages_ticket_id ON messages (ticket_id);

CREATE TABLE IF NOT EXISTS ai_drafts (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id   UUID NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
    body        VARCHAR NOT NULL,
    citations   JSON NOT NULL DEFAULT '[]',
    grounded    BOOLEAN NOT NULL DEFAULT true,               -- false: no answer found in the knowledge base
    status      VARCHAR NOT NULL DEFAULT 'pending',          -- pending | approved | edited | rejected
    final_body  VARCHAR,
    edit_ratio  FLOAT,                                       -- 0 = sent as written, 1 = fully rewritten
    model       VARCHAR,
    latency_ms  INTEGER,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    reviewed_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_ai_drafts_status ON ai_drafts (status);
CREATE INDEX IF NOT EXISTS ix_ai_drafts_ticket_id ON ai_drafts (ticket_id);

CREATE TABLE IF NOT EXISTS kb_articles (
    id         SERIAL PRIMARY KEY,
    title      VARCHAR(300) NOT NULL,
    body       VARCHAR NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS kb_chunks (
    id         SERIAL PRIMARY KEY,
    article_id INTEGER NOT NULL REFERENCES kb_articles (id) ON DELETE CASCADE,
    ordinal    INTEGER NOT NULL,
    content    VARCHAR NOT NULL,
    embedding  VECTOR(768)                                   -- NULL until embedded
);
CREATE INDEX IF NOT EXISTS ix_kb_chunks_article_id ON kb_chunks (article_id);
-- Keyword search on knowledge base text (used together with the vector search).
CREATE INDEX IF NOT EXISTS kb_chunks_tsv_idx ON kb_chunks USING gin (to_tsvector('english', content));

-- Databases created before this file was written by hand have no default values.
-- The SQL in the app relies on them, so set them here. This does nothing on a new database.
ALTER TABLE users ALTER COLUMN id SET DEFAULT gen_random_uuid(),
                  ALTER COLUMN role SET DEFAULT 'agent',
                  ALTER COLUMN created_at SET DEFAULT now();
ALTER TABLE tickets ALTER COLUMN id SET DEFAULT gen_random_uuid(),
                    ALTER COLUMN status SET DEFAULT 'new',
                    ALTER COLUMN ai_status SET DEFAULT 'pending',
                    ALTER COLUMN created_at SET DEFAULT now();
ALTER TABLE messages ALTER COLUMN id SET DEFAULT gen_random_uuid(),
                     ALTER COLUMN created_at SET DEFAULT now();
ALTER TABLE ai_drafts ALTER COLUMN id SET DEFAULT gen_random_uuid(),
                      ALTER COLUMN citations SET DEFAULT '[]',
                      ALTER COLUMN grounded SET DEFAULT true,
                      ALTER COLUMN status SET DEFAULT 'pending',
                      ALTER COLUMN created_at SET DEFAULT now();
ALTER TABLE kb_articles ALTER COLUMN updated_at SET DEFAULT now();

COMMIT;
