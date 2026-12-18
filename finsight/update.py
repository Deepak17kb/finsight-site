"""Automatic data update: prices, results, governance, new documents, search index and checks; then a report.

Each step runs on its own (a failing step never stops the others) and the database is compared before and after,
so the report says exactly what is new. Anything the update could not do itself becomes a "needs you" item with
the reason and, for documents, the link and the exact file name to save. The report goes to
data/cache/logs/update_<stamp>.md, a summary to data/cache/update_status.json (shown by scripts/check_setup.py),
and a Windows notification pops up when something is new or needs a person.
Usage and scheduling: scripts/update_all.py.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import text

from finsight.config import CACHE_DIR, ROOT

STATUS_FILE = CACHE_DIR / "update_status.json"
LOG_DIR = CACHE_DIR / "logs"
DOCKER_EXE = Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "DockerDesktop" / "Docker Desktop.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FAILED_LINE = re.compile(r"^.*\bFAILED\b.*$", re.M)   # loaders print this per company and may still exit 0
REMIND_EVERY_DAYS = 7               # an unchanged "needs you" list is notified again after this many days
CHECK_STEPS = [("check results", "check_xbrl.py", [], 600),
               ("check prices", "check_prices.py", [], 600)]


def fetch_steps(today: date) -> list[tuple[str, str, list[str], int]]:
    """(name, script, arguments, timeout in seconds). Governance asks NSE only for this and last year's
    announcements (events are only ever added, so older years add nothing; about 50 requests, not 230)."""
    return [("prices", "fetch_prices.py", [], 1200),
            ("results", "fetch_xbrl.py", [], 3600),
            ("governance", "fetch_governance.py", ["--announce-from", str(today.year - 1)], 3600)]


@dataclass
class StepResult:
    name: str
    ok: bool
    seconds: float
    detail: str = ""                 # last lines of output when it failed, or a one-line summary
    log: str = ""


@dataclass
class Report:
    started: str
    finished: str = ""
    steps: list[StepResult] = field(default_factory=list)
    new: dict[str, list[str]] = field(default_factory=dict)
    needs_you: list[str] = field(default_factory=list)
    waiting: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    report_file: str = ""
    notified: bool = False

    @property
    def ok(self) -> bool:
        return all(s.ok for s in self.steps) and not self.needs_you

    def summary(self) -> str:
        n_new = sum(len(v) for v in self.new.values())
        failed = [s.name for s in self.steps if not s.ok]
        parts = [f"{n_new} new" if n_new else "nothing new"]
        if self.needs_you:
            parts.append(f"{len(self.needs_you)} need you")
        if failed:
            parts.append("failed: " + ", ".join(failed))
        return ", ".join(parts)


# ----------------------------------------------------------------------------------------------- database ---
def database_ready() -> bool:
    from finsight.db import get_engine

    try:
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001 - any failure means "not reachable"
        return False


def ensure_database(wait: int = 240) -> str:
    """'' when Postgres answers. Otherwise start Docker Desktop (the container restarts by itself) and wait."""
    if database_ready():
        return ""
    if DOCKER_EXE.exists():
        subprocess.Popen([str(DOCKER_EXE)], creationflags=NO_WINDOW)
    deadline = time.time() + wait
    while time.time() < deadline:
        time.sleep(10)
        subprocess.run(["docker", "start", "finsight-postgres"], capture_output=True, creationflags=NO_WINDOW)
        if database_ready():
            return ""
    return ("The database is not reachable, so nothing was updated. Start Docker Desktop "
            f"({DOCKER_EXE}) and run scripts/update_all.py again.")


# ------------------------------------------------------------------------------------------------- steps ---
def step_problem(returncode: int, stdout: str, output: str) -> str:
    """'' if a script run went fine; else what went wrong (a non-zero exit, or per-company FAILED lines)."""
    if returncode != 0:
        return f"exit code {returncode}: " + " | ".join(output.strip().splitlines()[-4:])[:600]
    failed = FAILED_LINE.findall(stdout)
    return " | ".join(x.strip() for x in failed)[:600]


def run_script(name: str, script: str, args: list[str], timeout: int, stamp: str) -> StepResult:
    log = LOG_DIR / f"update_{stamp}_{name.replace(' ', '_')}.log"
    t0 = time.time()
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    python = Path(sys.executable).with_name("python.exe") if os.name == "nt" else Path(sys.executable)
    try:
        p = subprocess.run([str(python), str(ROOT / "scripts" / script), *args], cwd=ROOT, env=env, timeout=timeout,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        out = (p.stdout or "") + (p.stderr or "")
        detail = step_problem(p.returncode, p.stdout or "", out)
        ok = not detail
    except subprocess.TimeoutExpired as e:
        out, ok = str(e.stdout or ""), False
        detail = f"stopped after {timeout // 60} minutes"
    log.write_text(out, encoding="utf-8")
    return StepResult(name, ok, round(time.time() - t0, 1), detail, str(log))


def run_in_process(name: str, fn, stamp: str) -> tuple[StepResult, object]:
    t0 = time.time()
    try:
        value = fn()
        return StepResult(name, True, round(time.time() - t0, 1)), value
    except Exception as e:  # noqa: BLE001 - reported, never fatal to the other steps
        import traceback

        log = LOG_DIR / f"update_{stamp}_{name.replace(' ', '_')}.log"
        log.write_text(traceback.format_exc(), encoding="utf-8")
        return StepResult(name, False, round(time.time() - t0, 1), f"{type(e).__name__}: {str(e)[:300]}", str(log)), None


# -------------------------------------------------------------------------------------- what changed ---
def snapshot(conn) -> dict:
    q = lambda sql: conn.execute(text(sql)).all()  # noqa: E731
    return {
        "quarters": {(s, fy, fq) for s, fy, fq in q(
            "SELECT DISTINCT symbol, fiscal_year, fiscal_quarter FROM financial_facts "
            "WHERE source = 'xbrl' AND period_type = 'quarter'")},
        "years": {(s, fy) for s, fy in q(
            "SELECT DISTINCT symbol, fiscal_year FROM financial_facts WHERE source = 'xbrl' AND period_type = 'annual'")},
        "prices_to": {s: d for s, d in q("SELECT symbol, max(date) FROM prices GROUP BY 1")},
        "documents": {p for (p,) in q("SELECT path FROM documents WHERE is_current")},
        # by content, not id: derived events are deleted and re-inserted on every governance run
        "events": {(s, d, t, ti or "", u or "") for s, d, t, ti, u in q(
            "SELECT symbol, event_date, event_type, title, source_url FROM governance_events")},
        "shareholding": {(s, d) for s, d in q("SELECT DISTINCT symbol, period_end FROM shareholding")},
        "flags_open": {(t, s, m, fy, fq, d) for t, s, m, fy, fq, d in q(
            "SELECT flag_type, symbol, metric, fiscal_year, fiscal_quarter, details::text FROM data_quality_flags "
            "WHERE NOT resolved")},
    }


GROUP_OVER = 12                     # longer lists are summarised per company


def _per_company(items: list[tuple[str, str]]) -> list[str]:
    """[(symbol, label)] sorted -> one line per item, or one line per company when the list is long (a backfill)."""
    if len(items) <= GROUP_OVER:
        return [f"{s} {label}" for s, label in items]
    by: dict[str, list[str]] = {}
    for s, label in items:
        by.setdefault(s, []).append(label)
    return [f"{s}: {len(v)} ({v[0]} to {v[-1]})" if len(v) > 1 else f"{s} {v[0]}" for s, v in by.items()]


def changes(before: dict, after: dict) -> dict[str, list[str]]:
    """Human-readable list of what is new, by section (empty sections are left out)."""
    out: dict[str, list[str]] = {}
    add = lambda k, items: items and out.setdefault(k, []).extend(items)  # noqa: E731
    add("New quarterly results", _per_company([(s, f"Q{fq} FY{fy}") for s, fy, fq in
                                               sorted(after["quarters"] - before["quarters"])]))
    add("New annual results", _per_company([(s, f"FY{fy}") for s, fy in sorted(after["years"] - before["years"])]))
    add("New documents", sorted(after["documents"] - before["documents"]))
    add("New governance events", [f"{s} {d} {t}: {ti}" for s, d, t, ti, _ in sorted(after["events"] - before["events"],
                                                                                    key=str)])
    add("New shareholding quarters", _per_company([(s, str(d)) for s, d in
                                                   sorted(after["shareholding"] - before["shareholding"])]))
    old_max, new_max = max(before["prices_to"].values(), default=None), max(after["prices_to"].values(), default=None)
    if new_max and new_max != old_max:
        out["Prices"] = [f"daily prices now run to {new_max} (were to {old_max})"]
    add("New data-quality flags (please look)", [
        f"{t}: {s or ''} {m or ''} FY{fy or ''}{f' Q{fq}' if fq else ''} {d or ''}".replace("  ", " ")[:240]
        for t, s, m, fy, fq, d in sorted(after["flags_open"] - before["flags_open"], key=str)])
    return out


def unusual_new_quarters(conn, new_quarters: set[tuple]) -> list[str]:
    """New quarters the anomaly detector flags: worth a look before they are trusted (Phase 3 detector)."""
    if not new_quarters:
        return []
    from finsight.models.anomaly import movements, score

    s = score(movements(conn))
    hits = s[s.flagged & s.apply(lambda r: (r.symbol, r.fiscal_year, r.fiscal_quarter) in new_quarters, axis=1)]
    return [f"{r.symbol} Q{r.fiscal_quarter} FY{r.fiscal_year}: unusual statement movements "
            f"(anomaly score {r.anomaly_score:.2f}); compare with the results PDF" for r in hits.itertuples()]


# ---------------------------------------------------------------------------------------------- output ---
def write_report(r: Report, stamp: str) -> Path:
    lines = [f"# FinSight update {r.started}", "", f"**{r.summary()}**", ""]
    if r.needs_you:
        lines += ["## Needs you", ""] + [f"- {x}" for x in r.needs_you] + [""]
    for section, items in r.new.items():
        lines += [f"## {section}", ""] + [f"- {x}" for x in items] + [""]
    if r.waiting:
        lines += ["## Waiting (nothing to do yet)", ""] + [f"- {x}" for x in r.waiting] + [""]
    if r.notes:
        lines += ["## Notes", ""] + [f"- {x}" for x in r.notes] + [""]
    lines += ["## Steps", "", "| step | ok | seconds | detail |", "|---|---|---|---|"]
    lines += [f"| {s.name} | {'yes' if s.ok else '**no**'} | {s.seconds} | {s.detail.replace('|', '/')} |"
              for s in r.steps]
    lines += ["", "Step logs: " + ", ".join(f"`{Path(s.log).name}`" for s in r.steps if s.log)]
    path = LOG_DIR / f"update_{stamp}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def notify(title: str, message: str) -> bool:
    """A Windows notification (built-in .NET, no extra package). False if it could not be shown."""
    if os.name != "nt":
        return False
    esc = lambda s: s.replace("'", "''")[:250]  # noqa: E731
    ps = ("Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
          "$n = New-Object System.Windows.Forms.NotifyIcon; $n.Icon = [System.Drawing.SystemIcons]::Information; "
          f"$n.BalloonTipTitle = '{esc(title)}'; $n.BalloonTipText = '{esc(message)}'; $n.Visible = $true; "
          "$n.ShowBalloonTip(15000); Start-Sleep -Seconds 8; $n.Dispose()")
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           capture_output=True, timeout=60, creationflags=NO_WINDOW)
        return p.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def save_status(r: Report, last_notified: str | None = None) -> None:
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    data = {**asdict(r), "ok": r.ok, "summary": r.summary(), "last_notified": last_notified}
    STATUS_FILE.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")


def load_status() -> dict | None:
    return json.loads(STATUS_FILE.read_text(encoding="utf-8")) if STATUS_FILE.exists() else None


# ------------------------------------------------------------------------------------------------- run ---
def run(*, skip: set[str] = frozenset(), notify_when: str = "changes") -> Report:
    """The whole update. notify_when: 'changes' (new data, needs-you items or failures), 'always' or 'never'."""
    from finsight.agents.planner import ALIASES
    from finsight.config import load_universe
    from finsight.db import get_engine
    from finsight.ingest.discover import discover

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    r = Report(started=datetime.now().isoformat(sep=" ", timespec="seconds"))

    problem = ensure_database()
    if problem:
        r.steps.append(StepResult("database", False, 0, problem))
        r.needs_you.append(problem)
        return _finish(r, stamp, notify_when)

    engine = get_engine()
    with engine.connect() as conn:
        before = snapshot(conn)

    for name, script, args, timeout in fetch_steps(date.today()):
        if name not in skip:
            r.steps.append(run_script(name, script, args, timeout, stamp))

    saved = []
    if "documents" not in skip:
        covered = [c.symbol for c in load_universe().companies if c.doc_coverage]
        with engine.connect() as conn:
            step, outcomes = run_in_process("documents", lambda: discover(conn, covered, ALIASES), stamp)
        r.steps.append(step)
        failed = [o for o in outcomes or [] if o.status == "failed"]
        if failed:
            step.ok = False
            step.detail = "; ".join(f"{o.symbol}: {o.reason}" for o in failed)[:600]
        for o in outcomes or []:
            if o.status == "saved":
                saved.append(o)
            elif o.status == "waiting":
                r.waiting.append(f"{o.label}: {o.reason}")
            elif o.status == "needs_you":
                r.needs_you.append(needs_you_text(o))
    if saved:
        syms = sorted({o.symbol for o in saved})
        r.steps.append(run_script("document dates", "fetch_document_dates.py", [], 900, stamp))
        r.steps.append(run_script("search index", "build_doc_index.py", ["--symbols", *syms], 3600, stamp))
        if any(o.doc_type == "annual_report" for o in saved):
            r.steps.append(run_script("annual-report figures", "parse_pdfs.py", [], 3600, stamp))

    if "checks" not in skip:
        for name, script, args, timeout in CHECK_STEPS:
            r.steps.append(run_script(name, script, args, timeout, stamp))

    with engine.connect() as conn:
        after = snapshot(conn)
        r.new = changes(before, after)
        try:
            unusual = unusual_new_quarters(conn, after["quarters"] - before["quarters"])
        except Exception as e:  # noqa: BLE001
            unusual = [f"the anomaly check could not run ({type(e).__name__})"]
    if unusual:
        r.new["Unusual new quarters (please look)"] = unusual
    for s in r.steps:
        if not s.ok:
            log = f" Log: {Path(s.log).name}" if s.log else ""
            r.needs_you.append(f"Step '{s.name}' failed: {s.detail}.{log} It runs again next time; if it keeps "
                               "failing, run that script by hand to see why.")
    if saved:
        files = {_rel(o.path) for o in saved}
        r.new["New documents"] = sorted(set(r.new.get("New documents", [])) | files)
        r.notes.append("New documents were saved and indexed. config/document_dates.yaml and "
                       "config/document_sources_auto.yaml changed: commit them when convenient.")
    return _finish(r, stamp, notify_when)


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return p.as_posix()


def needs_you_text(o) -> str:
    """One discover.Outcome the update could not handle, as an instruction a person can follow."""
    links = (" Link(s) checked: " + ", ".join(o.links) + ".") if o.links else ""
    return (f"{o.label}: {o.reason}{links} Download it and save it as `{_rel(o.path)}`; the next update indexes it "
            "(or run scripts/build_doc_index.py now).")


def should_notify(r: Report, previous: dict | None, notify_when: str, now: datetime) -> bool:
    """'changes': new data, a failed step, or a "needs you" list that changed since the last run. An unchanged
    list is repeated only every REMIND_EVERY_DAYS, so a missing transcript does not pop up every evening."""
    if notify_when in ("always", "never"):
        return notify_when == "always"
    if r.new or not all(s.ok for s in r.steps):
        return True
    if not r.needs_you:
        return False
    prev = previous or {}
    if set(r.needs_you) != set(prev.get("needs_you") or []):
        return True
    last = prev.get("last_notified")
    return not last or (now - datetime.fromisoformat(last)).days >= REMIND_EVERY_DAYS


def _finish(r: Report, stamp: str, notify_when: str) -> Report:
    previous = load_status()
    now = datetime.now()
    r.finished = now.isoformat(sep=" ", timespec="seconds")
    r.report_file = str(write_report(r, stamp))
    if should_notify(r, previous, notify_when, now):
        first = r.needs_you[0] if r.needs_you else "; ".join(f"{k}: {len(v)}" for k, v in r.new.items())
        r.notified = notify(f"FinSight update: {r.summary()}", f"{first[:180]} Report: {Path(r.report_file).name}")
    last = r.finished if r.notified else (previous or {}).get("last_notified")
    save_status(r, last_notified=last)
    return r


def is_stale(status: dict | None, days: int = 3) -> bool:
    if not status:
        return True
    return (date.today() - datetime.fromisoformat(status["started"]).date()).days > days
