-- 008_documents_rag.sql
-- Phase 2: document store for RAG (annual reports + earnings-call transcripts).
-- Only companies with companies.doc_coverage = true get rows here (CLAUDE.md §4);
-- the loader and the retriever both enforce that. Design: docs/decisions.md ADR-008.

CREATE EXTENSION IF NOT EXISTS vector;

-- One row per document version (a changed file = new sha256 = new row; old rows
-- stay so audit trails can point at the exact version an answer used).
CREATE TABLE documents (
    doc_id          BIGSERIAL PRIMARY KEY,
    symbol          TEXT NOT NULL REFERENCES companies(symbol),
    doc_type        TEXT NOT NULL CHECK (doc_type IN ('annual_report', 'concall_transcript')),
    fiscal_year     INT  NOT NULL,
    fiscal_quarter  INT  CHECK (fiscal_quarter BETWEEN 1 AND 4),   -- NULL for annual reports
    path            TEXT NOT NULL,          -- relative to the repo, e.g. data/pdfs/TCS/FY2026_annual_report.pdf
    sha256          TEXT NOT NULL,
    n_pages         INT  NOT NULL,
    known_at        DATE NOT NULL,          -- when the document became public
    known_at_basis  TEXT NOT NULL,
    chunker_version TEXT NOT NULL,
    is_current      BOOLEAN NOT NULL DEFAULT TRUE,
    loaded_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (path, sha256, chunker_version)
);
CREATE UNIQUE INDEX documents_one_current ON documents (path) WHERE is_current;

-- Parents: an annual-report section (heading -> next heading) or a transcript speaker turn.
CREATE TABLE doc_sections (
    section_id   BIGSERIAL PRIMARY KEY,
    doc_id       BIGINT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    ord          INT    NOT NULL,
    kind         TEXT   NOT NULL CHECK (kind IN ('section', 'speaker_turn')),
    heading      TEXT,                     -- section heading, or the speaker's name
    page_start   INT    NOT NULL,
    page_end     INT    NOT NULL,
    UNIQUE (doc_id, ord)
);

-- Children: the retrievable units. A chunk never crosses a page, so every hit
-- has an exact page citation (PDF-viewer page number, 1-based).
CREATE TABLE doc_chunks (
    chunk_id          BIGSERIAL PRIMARY KEY,
    doc_id            BIGINT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    section_id        BIGINT REFERENCES doc_sections(section_id) ON DELETE CASCADE,
    ord               INT    NOT NULL,
    page              INT    NOT NULL,
    chunk_type        TEXT   NOT NULL CHECK (chunk_type IN ('text', 'table')),
    speakers          TEXT[],               -- transcript chunks: who is speaking
    text              TEXT   NOT NULL,      -- verbatim page text (what gets cited)
    n_words           INT    NOT NULL,
    injection_suspect BOOLEAN NOT NULL DEFAULT FALSE,   -- rule 7: matched an instruction-like pattern
    embedding         vector(384),          -- bge-small-en-v1.5, normalised (cosine)
    embed_model       TEXT,
    tsv               tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
    UNIQUE (doc_id, ord)
);
CREATE INDEX doc_chunks_doc_idx  ON doc_chunks (doc_id, page);
CREATE INDEX doc_chunks_tsv_idx  ON doc_chunks USING gin (tsv);
CREATE INDEX doc_chunks_emb_idx  ON doc_chunks USING hnsw (embedding vector_cosine_ops);

-- Retrieval reads only current versions of covered companies' documents.
CREATE VIEW rag_chunks AS
SELECT ch.*, d.symbol, d.doc_type, d.fiscal_year, d.fiscal_quarter, d.path, d.sha256 AS doc_sha256,
       d.known_at, s.heading AS section_heading
FROM doc_chunks ch
JOIN documents d   ON d.doc_id = ch.doc_id AND d.is_current
JOIN companies c   ON c.symbol = d.symbol AND c.doc_coverage
LEFT JOIN doc_sections s ON s.section_id = ch.section_id;
