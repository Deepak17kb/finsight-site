"""FinSight HTTP API (Phase 6).

    POST /ask                      {"question", "as_of"?} -> the verified answer (FinalAnswer), audit record stored
    GET  /ask/stream?question=...  server-sent events: one per agent step (plan, tool, draft, verdict), then "final"
    GET  /answers/{id}             the audit record of an answer
    POST /answers/{id}/replay      run the question again and report what changed
    GET  /companies                the 26 companies and whether FinSight has their documents
    GET  /companies/{symbol}       dashboard data, point in time (?as_of=YYYY-MM-DD), cached per data version
    GET  /companies/{symbol}/note.pdf   the research note (?summary=false skips the LLM summary)
    GET  /documents/{path}         a source PDF under data/pdfs, for clickable citations (#page=N works in browsers)
    GET  /evidence/page.png?doc=..&page=N&values=..   a cited page as an image, the answer's figures highlighted
    GET  /screener?metric=..&period=..&as_of=..       all 26 companies ranked on one ratio, point in time
    GET  /trust                    how FinSight checks its figures, and every data error those checks caught
    GET  /redteam/latest           the newest red-team run (scripts/red_team.py): trick questions and how FinSight did
    GET  /health
    GET  /                         the web UI (web/, served at /ui/): ask, companies, screener, data trust, red team

Run: .venv\\Scripts\\python.exe -m uvicorn finsight.api.app:app --port 8000
Agent runs are serialised by a lock: they share one GPU (reranker, sentiment model) and the local LLM.
"""

from __future__ import annotations

import json
import mimetypes
import os
import threading
import time
from collections import deque
from collections.abc import Iterator
from datetime import date
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import text

from finsight.api import dashboard as dash
from finsight.api import market as mkt
from finsight.config import DATA_DIR, DEMO, ROOT
from finsight.db import get_engine

PDF_ROOT = (DATA_DIR / "pdfs").resolve()
WEB_DIR = ROOT / "web"
CACHE_DIR = DATA_DIR / "cache" / "api"
MAX_QUESTION = 600
_RUN_LOCK = threading.Lock()
# The hosted demo spends free LLM quotas: cap agent runs per rolling hour (all visitors together).
DEMO_MAX_PER_HOUR = int(os.getenv("FINSIGHT_DEMO_MAX_PER_HOUR", "30"))
_runs: deque[float] = deque()
_RATE_LOCK = threading.Lock()

def _warm() -> None:
    """Fill the cache for Home's data once at start-up, so the first visitor after a cold start does not wait."""
    try:
        d = date.today()
        market_pulse(None); market_results(None, 6); market_race(None, 365); trust()
        for m in ("operating_margin", "revenue", "revenue_yoy"):   # Screener and the Companies page's cards
            screener(m, None, d)
        companies()
    except Exception:                                    # warming is best effort; requests compute on demand
        pass


@asynccontextmanager
async def lifespan(_: FastAPI):
    if DEMO:
        import threading
        threading.Thread(target=_warm, daemon=True).start()
    yield
    from finsight import tracing
    tracing.flush()                                     # send buffered Langfuse spans before the process exits


app = FastAPI(title="FinSight", version="0.6.0", lifespan=lifespan,
              description="Research copilot for Indian IT, AI and fintech companies: every figure verified, "
                          "every answer auditable.")

# Cross-origin access only for the origins listed in FINSIGHT_CORS_ORIGINS (comma-separated), e.g. the GitHub Pages
# copy of the web UI that calls the hosted demo. Unset (the default) means same-origin only.
_cors = [o.strip() for o in os.environ.get("FINSIGHT_CORS_ORIGINS", "").split(",") if o.strip()]
if _cors:
    from fastapi.middleware.cors import CORSMiddleware
    app.add_middleware(CORSMiddleware, allow_origins=_cors, allow_methods=["GET", "POST"], allow_headers=["*"])


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=MAX_QUESTION)
    as_of: date | None = None
    session_id: str | None = Field(default=None, max_length=100)    # groups a chat's turns in Langfuse


def _cache():
    from diskcache import Cache

    return Cache(str(CACHE_DIR))


def _cached(key: tuple, compute):
    """A result that only changes when the data does: kept on disk, keyed by the latest loader run."""
    with get_engine().connect() as conn:
        k = (*key, dash.data_stamp(conn))
        with _cache() as cache:
            hit = cache.get(k)
        if hit is None:
            hit = jsonable_encoder(compute(conn))
            with _cache() as cache:
                cache.set(k, hit, expire=7 * 24 * 3600)
    return hit


def _rate_limit() -> None:
    if not DEMO:
        return
    now = time.time()
    with _RATE_LOCK:
        while _runs and now - _runs[0] > 3600:
            _runs.popleft()
        if len(_runs) >= DEMO_MAX_PER_HOUR:
            raise HTTPException(429, f"The demo answers at most {DEMO_MAX_PER_HOUR} questions an hour (free LLM "
                                     f"quotas). Please try again in {int(3600 - (now - _runs[0])) // 60 + 1} minutes.")
        _runs.append(now)


def _question(q: str) -> str:
    q = q.strip()
    if not 3 <= len(q) <= MAX_QUESTION:
        raise HTTPException(422, f"question must be 3 to {MAX_QUESTION} characters")
    return q


@app.get("/health")
def health() -> dict:
    with get_engine().connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM companies")).scalar()
        prices = conn.execute(text("SELECT max(date) FROM prices_clean")).scalar()
        filed = conn.execute(text("SELECT max(known_at) FROM financial_facts")).scalar()
    return {"ok": True, "companies": n, "demo": DEMO,
            "prices_through": prices.isoformat() if prices else None,
            "latest_filing": filed.isoformat() if filed else None}


@app.post("/ask")
def ask(req: AskRequest) -> dict:
    from finsight.agents.graph import ask as run_ask

    q = _question(req.question)
    _rate_limit()
    with _RUN_LOCK, get_engine().connect() as conn:
        final = run_ask(conn, q, as_of=req.as_of, session_id=req.session_id, source="api")
        conn.commit()
    return jsonable_encoder(final)


def _sse(ev: dict) -> str:
    return f"data: {json.dumps(jsonable_encoder(ev), ensure_ascii=False)}\n\n"


@app.get("/ask/stream")
def ask_stream(question: str = Query(..., max_length=MAX_QUESTION), as_of: date | None = None,
               session_id: str | None = Query(None, max_length=100)) -> StreamingResponse:
    from finsight.agents.graph import stream

    q = _question(question)
    _rate_limit()

    def events() -> Iterator[str]:
        with _RUN_LOCK, get_engine().connect() as conn:
            try:
                for ev in stream(conn, q, as_of=as_of, session_id=session_id, source="api"):
                    if ev["event"] == "final":
                        conn.commit()                   # the audit record exists before the client sees its id
                    yield _sse(ev)
            except Exception as e:                      # noqa: BLE001 - the client must hear about it, not hang
                conn.rollback()
                yield _sse({"event": "error", "message": f"{type(e).__name__}: {str(e)[:300]}"})
    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/answers/{answer_id}")
def answer(answer_id: int) -> dict:
    from finsight.audit.trail import load

    with get_engine().connect() as conn:
        try:
            return jsonable_encoder(load(conn, answer_id))
        except KeyError:
            raise HTTPException(404, f"no answer {answer_id}") from None


@app.post("/answers/{answer_id}/replay")
def replay(answer_id: int) -> dict:
    from finsight.audit.trail import replay as run_replay

    _rate_limit()
    with _RUN_LOCK, get_engine().connect() as conn:
        try:
            rep = run_replay(conn, answer_id)
        except KeyError:
            raise HTTPException(404, f"no answer {answer_id}") from None
        conn.commit()
    return jsonable_encoder(rep)


@app.get("/redteam/latest")
def redteam_latest() -> dict:
    """The newest red-team run (eval/redteam/, written by scripts/red_team.py)."""
    from finsight.redteam import latest_run

    run = latest_run(ROOT / "eval" / "redteam")
    if run is None:
        raise HTTPException(404, "no red-team run yet: run scripts/red_team.py")
    return run


@app.get("/companies")
def companies() -> list[dict]:
    with get_engine().connect() as conn:
        return dash.companies(conn)


@app.get("/companies/{symbol}")
def company(symbol: str, as_of: date | None = None) -> dict:
    d = as_of or date.today()
    with get_engine().connect() as conn:
        sym = symbol.upper()
        if dash.company_row(conn, sym) is None:
            raise HTTPException(404, f"unknown company {symbol}")
        key = ("dashboard", dash.DASHBOARD_VERSION, sym, d.isoformat(), dash.data_stamp(conn))
        with _cache() as cache:
            hit = cache.get(key)
            if hit is not None:
                return hit
            with _RUN_LOCK:                             # the report and call engines load GPU models
                out = dash.dashboard(conn, sym, d)
            cache.set(key, out, expire=7 * 24 * 3600)
    return out


@app.get("/companies/{symbol}/note.pdf")
def note(symbol: str, summary: bool = True, as_of: date | None = None) -> FileResponse:
    from finsight.report.note import build

    with _RUN_LOCK, get_engine().connect() as conn:
        sym = symbol.upper()
        if dash.company_row(conn, sym) is None:
            raise HTTPException(404, f"unknown company {symbol}")
        n = build(conn, sym, as_of=as_of, summary=summary)
        conn.commit()                                   # the summary is an audited answer
    return FileResponse(n.path, media_type="application/pdf", filename=Path(n.path).name)


def _pdf_path(path: str) -> Path:
    """Only PDFs under data/pdfs (the indexed source documents); nothing else on disk is reachable."""
    p = (ROOT / path).resolve() if path.startswith("data/") else (PDF_ROOT / path).resolve()
    if not p.is_relative_to(PDF_ROOT) or p.suffix.lower() != ".pdf" or not p.is_file():
        raise HTTPException(404, "no such document")
    return p


@app.get("/evidence/page.png")
def evidence_page(doc: str = Query(..., max_length=300), page: int = Query(..., ge=1, le=2000),
                  values: str = Query("", max_length=400), dpi: int = Query(110, ge=60, le=160)) -> Response:
    """Page ``page`` of a source PDF as a PNG, every word whose value is in ``values`` (comma separated) highlighted."""
    from finsight.api.evidence import page_png, parse_values

    p = _pdf_path(doc)
    key = ("evidence", str(p), p.stat().st_mtime, page, values, dpi)
    with _cache() as cache:
        hit = cache.get(key)
        if hit is None:
            try:
                hit = page_png(p, page, parse_values(values), dpi)
            except IndexError as e:
                raise HTTPException(404, str(e)) from None
            cache.set(key, hit, expire=30 * 24 * 3600)
    png, hits = hit
    return Response(png, media_type="image/png", headers={"X-Highlights": str(hits), "Cache-Control": "max-age=86400"})


@app.get("/screener")
def screener(metric: str = "operating_margin", period: str | None = None, as_of: date | None = None) -> dict:
    import pandas as pd

    from finsight.analysis.screener import ratios_as_of, screen

    d = as_of or date.today()
    with get_engine().connect() as conn:
        key = ("screener", metric, period, d.isoformat(), dash.data_stamp(conn))
        with _cache() as cache:
            hit = cache.get(key)
            if hit is not None:
                return hit
            try:
                out = screen(ratios_as_of(conn, d), pd.DataFrame(dash.companies(conn)), metric, period)
            except ValueError as e:
                raise HTTPException(422, str(e)) from None
            out["as_of"] = d.isoformat()
            cache.set(key, out, expire=7 * 24 * 3600)
    return out


@app.get("/market")
def market_pulse(as_of: date | None = None) -> dict:
    """Latest prices, 1D/1W/1M/1Y moves and sparklines for every company and NIFTY IT, as known on `as_of`."""
    d = as_of or date.today()
    return _cached(("market", d.isoformat()), lambda conn: mkt.pulse(conn, d))


@app.get("/market/results")
def market_results(as_of: date | None = None, limit: int = 12) -> list[dict]:
    """The latest quarterly results filed, newest first, with revenue and its YoY change."""
    d = as_of or date.today()
    n = max(1, min(limit, 26))
    return _cached(("results", d.isoformat(), n), lambda conn: mkt.recent_results(conn, d, n))


@app.get("/market/race")
def market_race(as_of: date | None = None, days: int = 365) -> dict:
    """Every company's price change since the start of the window, about weekly, for the bar race (point in time)."""
    d = as_of or date.today()
    n = max(30, min(days, 1100))
    return _cached(("race", d.isoformat(), n), lambda conn: mkt.race(conn, d, n))


@app.get("/trust")
def trust() -> dict:
    from finsight.analysis.trust import trust_report

    return _cached(("trust",), trust_report)


@app.get("/documents/{path:path}")
def document(path: str) -> FileResponse:
    """Only PDFs under data/pdfs (the indexed source documents); nothing else on disk is reachable."""
    p = _pdf_path(path)
    return FileResponse(p, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{p.name}"'})


# ------------------------------------------------------------------------------------------------ web UI --
# Windows can map .js to text/plain in the registry, which breaks ES modules: register the types explicitly.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("font/woff2", ".woff2")


# Read-only data that changes at most once a day: browsers may reuse it for a few minutes (navigation stays instant).
_SHORT_CACHE = ("/market", "/trust", "/screener", "/companies", "/redteam/latest")


@app.middleware("http")
async def _short_browser_cache(request, call_next):
    resp = await call_next(request)
    if request.method == "GET" and resp.status_code == 200 and request.url.path.startswith(_SHORT_CACHE) \
            and "cache-control" not in resp.headers:
        resp.headers["Cache-Control"] = "max-age=300"
    return resp


@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    return RedirectResponse("/ui/")


class _UIFiles(StaticFiles):
    """The UI's files, revalidated on every load (cheap 304s), so a new version shows without a hard refresh."""

    async def get_response(self, path: str, scope):  # type: ignore[no-untyped-def]
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


if WEB_DIR.is_dir():
    app.mount("/ui", _UIFiles(directory=WEB_DIR, html=True), name="ui")
