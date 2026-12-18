"""The data shipped with the hosted demo (deploy/hf_space), and its loader.

Shipped: companies, XBRL/PDF financial facts, daily prices, data-quality flags and the governance tables.
Not shipped: documents, chunks, tables, BM25 terms, guidance extracted from transcripts, answer audit records,
loader logs, and the raw NSE pledge replies (``pledge_snapshots.raw`` is emptied). Every company gets
``doc_coverage = false``, which is true of the demo: it holds no documents, so the code-enforced coverage rules
(CLAUDE.md section 4) decline commentary questions with the reason.

    export(conn, out_dir)  writes <table>.csv.gz + manifest.json from the real database (run on the laptop)
    load(engine, in_dir)   applies the migrations to an empty database and loads those files (run in the container)
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Engine, text

# table -> SELECT list (order = load order; companies first for the foreign keys)
TABLES: dict[str, str] = {
    "companies": "symbol, name, segment, yf_ticker, false AS doc_coverage, confirmed, updated_at",
    "financial_facts": "*",
    "prices": "*",
    "data_quality_flags": "*",
    "audit_reports": "*",
    "board_snapshots": "*",
    "shareholding": "*",
    "governance_events": "*",
    "pledge_snapshots": "symbol, as_of, known_at, promoter_holding_pct, promoter_shares, depository_pledged_shares, "
                        "depository_pledged_pct_of_total, total_issued_shares, '{}'::jsonb AS raw, recorded_at, "
                        "promoter_encumbered_shares, promoter_encumbered_pct_of_promoter, "
                        "promoter_encumbered_pct_of_total",
}
NOT_SHIPPED = ["documents", "doc_sections", "doc_chunks", "doc_tables", "doc_table_rows", "doc_chunk_terms",
               "bm25_chunks", "bm25_terms", "bm25_corpus", "guidance_items", "answer_audit", "ingest_runs"]


def export(engine: Engine, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict = {"created_at": datetime.now(timezone.utc).isoformat(), "tables": {}}
    raw = engine.raw_connection()
    try:
        cur = raw.cursor()
        for t, cols in TABLES.items():
            buf = io.BytesIO()
            with cur.copy(f"COPY (SELECT {cols} FROM public.{t}) TO STDOUT WITH (FORMAT csv, HEADER)") as cp:
                for chunk in cp:
                    buf.write(chunk)
            data = buf.getvalue()
            (out_dir / f"{t}.csv.gz").write_bytes(gzip.compress(data, mtime=0))
            manifest["tables"][t] = {"rows": max(data.count(b"\n") - 1, 0), "sha256": hashlib.sha256(data).hexdigest()}
        cur.execute("SELECT max(finished_at) FROM ingest_runs WHERE status = 'ok'")
        last = cur.fetchone()[0]
        manifest["data_as_of"] = (last or datetime.now(timezone.utc)).isoformat()
    finally:
        raw.close()
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def load(engine: Engine, in_dir: Path) -> dict:
    from finsight.migrate import apply_migrations

    apply_migrations(engine)
    manifest = json.loads((in_dir / "manifest.json").read_text(encoding="utf-8"))
    raw = engine.raw_connection()
    try:
        cur = raw.cursor()
        for t in TABLES:
            data = gzip.decompress((in_dir / f"{t}.csv.gz").read_bytes())
            if hashlib.sha256(data).hexdigest() != manifest["tables"][t]["sha256"]:
                raise SystemExit(f"{t}.csv.gz does not match manifest.json")
            header = data.split(b"\n", 1)[0].decode()
            with cur.copy(f"COPY public.{t} ({header}) FROM STDIN WITH (FORMAT csv, HEADER)") as cp:
                cp.write(data)
            if "id" in header.split(","):                  # move the id sequence past the loaded rows
                cur.execute("SELECT pg_get_serial_sequence(%s, 'id')", (f"public.{t}",))
                seq = cur.fetchone()[0]
                if seq:
                    cur.execute(f"SELECT setval(%s, coalesce((SELECT max(id) FROM public.{t}), 1))", (seq,))
        # one stamp row, so the API's dashboard cache keys on the snapshot date (loader logs are not shipped)
        cur.execute("""INSERT INTO ingest_runs (loader, target, status, rows_written, details, started_at, finished_at)
                       VALUES ('demo_snapshot', 'all', 'ok', 0, '{}'::jsonb, %s, %s)""",
                    (manifest["data_as_of"], manifest["data_as_of"]))
        raw.commit()
        cur.execute("SELECT count(*) FROM companies")
        n = cur.fetchone()[0]
    finally:
        raw.close()
    return {"companies": n, **{t: v["rows"] for t, v in manifest["tables"].items()}}


if __name__ == "__main__":                        # python -m finsight.demo_data load <dir>
    from finsight.db import get_engine

    if len(sys.argv) != 3 or sys.argv[1] != "load":
        raise SystemExit("usage: python -m finsight.demo_data load <dir>")
    print(json.dumps(load(get_engine(), Path(sys.argv[2]))))
