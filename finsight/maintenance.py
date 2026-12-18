"""Database housekeeping helpers (used by scripts/maintain_db.py)."""

from __future__ import annotations

from sqlalchemy import Connection, text

# Keep, per (loader, target): the latest run of any status, and the latest 'ok'
# run (it carries the SHA-256 used for change detection). Everything older is
# redundant log noise (repeated 'skipped_unchanged', superseded errors).
_PRUNE = text("""
WITH ranked AS (
    SELECT id, status,
           row_number() OVER (PARTITION BY loader, target ORDER BY started_at DESC, id DESC) AS rn_any,
           row_number() OVER (PARTITION BY loader, target, (status = 'ok') ORDER BY started_at DESC, id DESC) AS rn_status
    FROM ingest_runs
)
DELETE FROM ingest_runs r USING ranked k
WHERE r.id = k.id
  AND k.rn_any > 1
  AND NOT (k.status = 'ok' AND k.rn_status = 1)
""")


def prune_ingest_runs(conn: Connection) -> int:
    """Delete redundant ingest-run rows; returns how many were removed."""
    return conn.execute(_PRUNE).rowcount
