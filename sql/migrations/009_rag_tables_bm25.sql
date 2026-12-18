-- 009_rag_tables_bm25.sql
-- Phase 2, chunker v3 (ADR-009): structured tables, speaker roles, call dates, the
-- context header used by every retriever, and term statistics for real BM25.

ALTER TABLE documents    ADD COLUMN event_date DATE;        -- transcripts: the day of the call (known_at = day published)
ALTER TABLE doc_sections ADD COLUMN role TEXT CHECK (role IN ('management', 'analyst', 'moderator'));

-- Tables as structured rows (annual reports).
CREATE TABLE doc_tables (
    table_id    BIGSERIAL PRIMARY KEY,
    doc_id      BIGINT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    ord         INT    NOT NULL,
    page        INT    NOT NULL,
    section_id  BIGINT REFERENCES doc_sections(section_id) ON DELETE CASCADE,
    basis       TEXT   CHECK (basis IN ('consolidated', 'standalone')),
    stub        TEXT,                       -- text above the labels: unit, "Particulars"
    columns     TEXT[] NOT NULL,            -- column headers, '' where none was found
    n_rows      INT    NOT NULL,
    bbox        REAL[] NOT NULL,            -- x0, y0, x1, y1 on the page
    UNIQUE (doc_id, ord)
);
CREATE TABLE doc_table_rows (
    table_id  BIGINT NOT NULL REFERENCES doc_tables(table_id) ON DELETE CASCADE,
    ord       INT    NOT NULL,
    label     TEXT   NOT NULL,
    cells     TEXT[] NOT NULL,              -- one per column, as printed; '' = blank
    PRIMARY KEY (table_id, ord)
);
CREATE INDEX doc_tables_page_idx ON doc_tables (doc_id, page);

-- Chunks: link to the table, token count, basis, and the context header. The header is
-- searchable (dense, BM25, reranker) but the citation text stays verbatim in `text`.
DROP VIEW rag_chunks;
ALTER TABLE doc_chunks
    ADD COLUMN table_id BIGINT REFERENCES doc_tables(table_id) ON DELETE CASCADE,
    ADD COLUMN n_tokens INT,
    ADD COLUMN basis    TEXT CHECK (basis IN ('consolidated', 'standalone')),
    ADD COLUMN roles    TEXT[],
    ADD COLUMN context  TEXT NOT NULL DEFAULT '',
    DROP COLUMN tsv;
ALTER TABLE doc_chunks
    ADD COLUMN tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', context || ' ' || text)) STORED;
CREATE INDEX doc_chunks_tsv_idx ON doc_chunks USING gin (tsv);

-- BM25: term frequencies per chunk and corpus statistics (rebuilt after each load).
CREATE TABLE doc_chunk_terms (
    lexeme    TEXT   NOT NULL,
    chunk_id  BIGINT NOT NULL REFERENCES doc_chunks(chunk_id) ON DELETE CASCADE,
    tf        INT    NOT NULL,
    PRIMARY KEY (lexeme, chunk_id)
);
CREATE INDEX doc_chunk_terms_chunk_idx ON doc_chunk_terms (chunk_id);
CREATE TABLE bm25_terms  (lexeme TEXT PRIMARY KEY, df INT NOT NULL);
CREATE TABLE bm25_chunks (chunk_id BIGINT PRIMARY KEY REFERENCES doc_chunks(chunk_id) ON DELETE CASCADE, len INT NOT NULL);
CREATE TABLE bm25_corpus (
    one     BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (one),
    n       INT NOT NULL,
    avg_len DOUBLE PRECISION NOT NULL
);

CREATE VIEW rag_chunks AS
SELECT ch.chunk_id, ch.doc_id, ch.section_id, ch.ord, ch.page, ch.chunk_type, ch.speakers, ch.roles, ch.text,
       ch.context, ch.n_words, ch.n_tokens, ch.basis, ch.table_id, ch.injection_suspect, ch.embedding,
       ch.embed_model, ch.tsv,
       d.symbol, d.doc_type, d.fiscal_year, d.fiscal_quarter, d.path, d.sha256 AS doc_sha256,
       d.known_at, d.event_date, s.heading AS section_heading
FROM doc_chunks ch
JOIN documents d   ON d.doc_id = ch.doc_id AND d.is_current
JOIN companies c   ON c.symbol = d.symbol AND c.doc_coverage
LEFT JOIN doc_sections s ON s.section_id = ch.section_id;
