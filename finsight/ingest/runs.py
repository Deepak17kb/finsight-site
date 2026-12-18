"""ingest_runs bookkeeping and SHA-256 change detection."""

from __future__ import annotations

import hashlib

from sqlalchemy import Connection, func, insert, select

from finsight.schema import ingest_runs


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def last_ok_sha(conn: Connection, loader: str, target: str) -> str | None:
    """SHA-256 of the content the last successful run loaded (None if never loaded)."""
    t = ingest_runs.c
    return conn.execute(
        select(t.content_sha256)
        .where(t.loader == loader, t.target == target, t.status == "ok")
        .order_by(t.started_at.desc(), t.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def record_run(
    conn: Connection,
    loader: str,
    target: str,
    status: str,
    content_sha256: str | None = None,
    rows_written: int = 0,
    details: dict | None = None,
) -> None:
    conn.execute(
        insert(ingest_runs).values(
            loader=loader,
            target=target,
            status=status,
            content_sha256=content_sha256,
            rows_written=rows_written,
            details=details or {},
            finished_at=func.now(),
        )
    )
