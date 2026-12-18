"""Sync config/companies.yaml into the companies table."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import Connection, delete, exists, func, select, text
from sqlalchemy.dialects.postgresql import insert

from finsight.config import Universe
from finsight.schema import companies, financial_facts, prices

_COLS = ["name", "segment", "yf_ticker", "doc_coverage", "confirmed"]


@dataclass
class SyncResult:
    written: int = 0                                   # inserted or changed
    removed: list[str] = field(default_factory=list)   # dropped from YAML, deleted
    kept_stale: list[str] = field(default_factory=list)  # dropped from YAML but facts reference them


def load_companies(conn: Connection, universe: Universe) -> SyncResult:
    """Upsert YAML companies; delete DB companies no longer in YAML unless facts reference them.

    A deleted company's prices are deleted too (prices has no FK, so they would
    otherwise linger). The market index is never touched here.
    """
    res = SyncResult()
    stmt = insert(companies).values([c.model_dump() for c in universe.companies])
    changed = " OR ".join(f"companies.{c} IS DISTINCT FROM excluded.{c}" for c in _COLS)
    stmt = stmt.on_conflict_do_update(
        index_elements=["symbol"],
        set_={**{c: stmt.excluded[c] for c in _COLS}, "updated_at": func.now()},
        where=text(changed),
    ).returning(companies.c.symbol)
    res.written = len(conn.execute(stmt).all())

    wanted = {c.symbol for c in universe.companies}
    in_db = set(conn.execute(select(companies.c.symbol)).scalars())
    for symbol in sorted(in_db - wanted):
        referenced = conn.execute(
            select(exists().where(financial_facts.c.symbol == symbol))
        ).scalar_one()
        if referenced:
            res.kept_stale.append(symbol)
        else:
            conn.execute(delete(prices).where(prices.c.symbol == symbol))
            conn.execute(delete(companies).where(companies.c.symbol == symbol))
            res.removed.append(symbol)
    return res
