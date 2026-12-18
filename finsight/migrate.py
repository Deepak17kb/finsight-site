"""Minimal, idempotent SQL migration runner.

Applies sql/migrations/NNN_*.sql in order, each in its own transaction, and
records (filename, sha256) in schema_migrations. Editing an already-applied
migration is an error: write a new migration instead.

Usage:  python -m finsight.migrate
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy import Engine

from finsight.config import MIGRATIONS_DIR

_BOOKKEEPING = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    filename    TEXT PRIMARY KEY,
    sha256      TEXT NOT NULL,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


class MigrationError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    """Hash with line endings normalised to LF, so the same migration checked out with
    Windows (CRLF) line endings is never mistaken for an edited one."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def apply_migrations(engine: Engine, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations. Returns the filenames applied in this call."""
    files = sorted(migrations_dir.glob("[0-9][0-9][0-9]_*.sql"))
    applied_now: list[str] = []
    raw = engine.raw_connection()
    try:
        pg = raw.driver_connection  # psycopg connection: runs multi-statement SQL as-is
        pg.rollback()
        # autocommit => each `with pg.transaction()` below is a real top-level
        # transaction that commits, not a savepoint inside an implicit one.
        pg.autocommit = True
        with pg.transaction():
            pg.execute(_BOOKKEEPING)
        done = {row[0]: row[1] for row in pg.execute("SELECT filename, sha256 FROM schema_migrations")}
        for path in files:
            sha = _sha256(path)
            if path.name in done:
                if done[path.name] != sha:
                    raise MigrationError(
                        f"{path.name} changed after it was applied. "
                        "Do not edit applied migrations; add a new one."
                    )
                continue
            with pg.transaction():
                pg.execute(path.read_text(encoding="utf-8"))
                pg.execute(
                    "INSERT INTO schema_migrations (filename, sha256) VALUES (%s, %s)", (path.name, sha)
                )
            applied_now.append(path.name)
    finally:
        raw.driver_connection.autocommit = False
        raw.close()
    return applied_now


def main() -> None:
    from finsight.db import get_engine

    applied = apply_migrations(get_engine())
    print("Applied:", ", ".join(applied) if applied else "nothing (up to date)")


if __name__ == "__main__":
    main()
