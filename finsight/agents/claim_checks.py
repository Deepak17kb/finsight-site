"""Verifier v2: the words around a figure must agree with the evidence, not only the figure itself.

Three checks, each fired only by a clear contradiction (a false alarm turns a good answer into a refusal):
- direction: "increased/fell ... from A to B" must agree with A vs B, and "grew/declined by {c1}" with the sign of
  the percent change code computed for c1 (this also catches one whose a and b were swapped; the verifier passes
  percent changes only, since a swapped difference keeps its size and "a decline of {c2}" reads correctly);
- label: when the answer names a metric for a figure ("revenue of 1,62,990"), and every place that figure occurs in
  the cited evidence is labelled with a different metric (that row says "Employee benefit expenses"), it is
  rejected. A place with no recognisable metric (a table cell under a header the passage does not repeat) is
  unknown, never a contradiction;
- unit: a figure given as a percentage that the evidence has only as an amount, or the reverse.

Not caught, by design: a figure taken from the wrong row when the label is copied correctly (the Q023 kind:
"Americas" where the reference means "North America"), and periods (table columns carry the year in a header).
"""

from __future__ import annotations

import re
from decimal import Decimal

from finsight.agents.schemas import Evidence
from finsight.rag.figures import Span, figure_spans

# Metric names, most specific first: a matched phrase is blanked so its words cannot also match a broader name.
METRICS: list[tuple[str, str]] = [
    ("total_income", r"\btotal income\b"),
    ("other_income", r"\bother income\b"),
    ("pbt", r"\bprofit before (?:[\w,]+ ){0,4}tax\b|\bPBT\b"),
    ("net_profit", r"\bnet profit\b|\bprofit after tax\b|\bPAT\b|\bprofits? for the (?:year|period|quarter)\b|"
                   r"\bnet income\b|\bbottom[- ]?line\b|\bprofit attributable\b|\bnet earnings\b"),
    ("operating_profit", r"\boperating profit\b|\bEBIT\b|\boperating income\b"),
    ("ebitda", r"\bEBITDA\b"),
    ("employee_cost", r"\bemployee (?:benefits? )?(?:costs?|expenses?)\b|\bstaff costs?\b|\bpersonnel (?:costs?|expenses?)\b"),
    ("eps", r"\bEPS\b|\bearnings per (?:equity )?share\b"),
    ("tax", r"\btax expenses?\b|\bincome tax\b|\bcurrent tax\b|\bdeferred tax\b|\btotal tax\b"),
    ("depreciation", r"\bdepreciation\b|\bamorti[sz]ation\b"),
    ("finance_cost", r"\bfinance costs?\b|\binterest expenses?\b"),
    ("free_cash_flow", r"\bfree cash flows?\b|\bFCF\b"),
    ("cash_flow", r"\bcash flows?\b|\bcash generated\b"),
    ("capex", r"\bcapital expenditure\b|\bcapex\b"),
    ("revenue", r"\brevenues?\b|\bturnover\b|(?<!cost of )\bsales\b|\btop[- ]?line\b|\bincome from operations\b"),
    ("headcount", r"\bheadcount\b|\bemployees\b(?! (?:benefit|cost|expense|stock))|\bworkforce\b"),
    ("attrition", r"\battrition\b"),
    ("dividend", r"\bdividends?\b"),
    ("debt", r"\bdebt\b|\bborrowings?\b"),
    ("equity", r"\btotal equity\b|\bnet worth\b|\bshareholders'? (?:equity|funds)\b"),
    ("assets", r"\btotal assets\b"),
    ("deal_value", r"\bTCV\b|\btotal contract value\b|\bdeal wins?\b"),
    ("gmv", r"\bGMV\b|\bgross merchandi[sz]e value\b"),
    ("users", r"\bMTUs?\b|\bmonthly transacting users\b"),
    ("disbursement", r"\bdisburs\w*\b"),
    ("csr", r"\bCSR\b|\bcorporate social responsibility\b"),
    ("emissions", r"\bemissions?\b|\bGHG\b|\bscope [123]\b|\bcarbon\b"),
    ("promoter", r"\bpromoters?\b"),
    ("margin", r"\bmargins?\b"),
]
_METRIC_RES = [(name, re.compile(p, re.I)) for name, p in METRICS]

UP = r"increased|increases|increase|rose|risen|rises|rise|grew|grown|grows|growth|climbed|jumped|improved|" \
     r"expanded|gained|surged|went up|was up|were up|higher"
DOWN = r"decreased|decreases|decrease|declined|declines|decline|fell|fallen|falls|fall|dropped|drops|drop|dipped|" \
       r"shrank|shrunk|contracted|contraction|reduced|reduction|slipped|went down|was down|were down|lower"
_DIRECTION = re.compile(rf"\b(?P<up>{UP})\b|\b(?P<down>{DOWN})\b", re.I)
_NEGATED = re.compile(r"\b(?:not|no|never|neither|nor)\s+(?:\w+\s+)?$|n't\s+(?:\w+\s+)?$", re.I)
# a calculation's direction comes from a verb right before it ("rose by {c1}", "a decline of {c1}")
_CALC_DIRECTION = re.compile(
    rf"\b(?:(?P<up>increased|rose|grew|climbed|jumped|improved|expanded|gained|surged|went up|was up|were up)|"
    rf"(?P<down>decreased|declined|fell|dropped|dipped|shrank|contracted|slipped|went down|was down|were down)|"
    rf"an? (?P<upn>increase|rise|jump|gain) of|an? (?P<downn>decrease|decline|fall|drop|reduction|dip) of)"
    rf"(?:\s+by)?(?:\s+(?:about|around|nearly|roughly|approximately|some|over|almost))?\s*$", re.I)
_CLAUSE_BREAK = re.compile(r";|,(?!\d)|\bwhile\b|\bwhereas\b|\bbut\b|\band\b", re.I)
_MONEY = re.compile(r"₹|\bRs\.?|\bINR\b|US\$|\$|€|£")
_MONEY_AFTER = re.compile(r"^\s*(?:INR\s*|Rs\.?\s*|₹\s*)?(?:crores?|cr\b|lakhs?|lacs?|million|mn\b|billion|bn\b)", re.I)


def metric_terms(text: str) -> list[tuple[int, int, str]]:
    """(start, end, metric) for every metric phrase, specific names first."""
    out, blank = [], text
    for name, rx in _METRIC_RES:
        for m in rx.finditer(blank):
            out.append((m.start(), m.end(), name))
        blank = rx.sub(lambda m: " " * len(m.group()), blank)
    return sorted(out)


def _unit(text: str, s: Span) -> str | None:
    if s.percent:
        return "percent"
    if _MONEY.search(text[max(0, s.start - 2):s.end]) or _MONEY_AFTER.search(text[s.end:s.end + 14]):
        return "amount"
    return None


def _draft_labels(sentence: str, spans: list[Span], i: int) -> set[str]:
    """Metric names the sentence attaches to figure i: the nearest phrase before it (with any phrase touching it,
    as in "net profit margin"), plus phrases after it up to the next figure or clause break."""
    terms = metric_terms(sentence)
    s = spans[i]
    before = [t for t in terms if t[1] <= s.start]
    out = set()
    if before:
        last = before[-1]
        out |= {t[2] for t in before if t[0] >= last[0] - 25}
    stop = spans[i + 1].start if i + 1 < len(spans) else len(sentence)
    tail = sentence[s.end:stop]
    cut = re.search(r"[;,](?!\d)|\band\b|\bwhile\b|\bwhereas\b", tail)
    end = s.end + (cut.start() if cut else len(tail))
    out |= {t[2] for t in terms if s.end <= t[0] < end}
    return out


_CELL_SEP = " | "
_HEADER_AMOUNT = re.compile(r"crore|₹|\bINR\b|\bRs\b|million|lakh", re.I)
_HEADER_PERCENT = re.compile(r"%|\bpct\b|percent", re.I)


def _cells(line: str) -> list[tuple[int, int, str]]:
    """(start, end, text) of each ' | '-separated cell of a table line."""
    out, pos = [], 0
    for part in line.split(_CELL_SEP):
        out.append((pos, pos + len(part), part))
        pos += len(part) + len(_CELL_SEP)
    return out


def _is_header(cells: list[tuple[int, int, str]]) -> bool:
    return len(cells) >= 2 and not any(s.figure.strong for c in cells for s in figure_spans(c[2]))


def _names(text: str) -> set[str]:
    return {t[2] for t in metric_terms(re.sub(r"[_']", " ", text))}


def _evidence_places(e: Evidence, value: Decimal) -> list[tuple[set[str], str | None, str]]:
    """Each place ``value`` occurs in this evidence: (metric names, unit, where). The names come from the figure's
    line and, in a ' | ' table, from its column header (a SQL result's "revenue | net_profit" header tells the two
    figures under it apart). A SQL figure with neither falls back to the metric names in the SQL itself."""
    sql_names = _names(e.sql) if e.tool == "sql" and e.sql else set()
    out, header = [], None
    for line in e.text.splitlines():
        cells = _cells(line) if _CELL_SEP in line else None
        if cells is None:
            header = None                              # a header covers only the table rows right under it
        elif _is_header(cells):
            header = cells
            continue
        for s in figure_spans(line):
            if s.figure.value != value:
                continue
            names, unit = _names(line), _unit(line, s)
            col = next((k for k, c in enumerate(cells) if c[0] < s.end <= c[1]), None) if cells else None
            if header and col is not None and len(cells) == len(header):
                head = header[col][2]
                names |= _names(head)
                if unit is None and _HEADER_PERCENT.search(head):
                    unit = "percent"
                elif unit is None and _HEADER_AMOUNT.search(head):
                    unit = "amount"
            names = names or sql_names
            where = "the SQL result" if sql_names else line.strip()[:120]
            out.append((names, unit, where))
    return out


def label_and_unit_problems(sentence: str, n: int, cited: list[Evidence], question: str) -> list[str]:
    problems = []
    spans = figure_spans(sentence)
    in_question = {s.figure.value for s in figure_spans(question)}
    for i, s in enumerate(spans):
        if not s.figure.strong or s.figure.value in in_question:
            continue
        places = [p for e in cited for p in _evidence_places(e, s.figure.value)]
        if not places:
            continue                                   # absent figures are the v1 check's job
        mine = _draft_labels(sentence, spans, i)
        if mine and all(p[0] and not (p[0] & mine) for p in places):
            theirs = ", ".join(sorted({t for p in places for t in p[0]}))
            problems.append(f"sentence {n} gives {s.figure.value} as {', '.join(sorted(mine))}, but in the cited "
                            f"evidence {s.figure.value} is {theirs} ({places[0][2]!r}); use the figure on the right line")
        unit = _unit(sentence, s)
        units = {p[1] for p in places}
        if unit and None not in units and unit not in units:
            problems.append(f"sentence {n} gives {s.figure.value} as {'a percentage' if unit == 'percent' else 'an amount'}"
                            f", but the cited evidence has {s.figure.value} only as "
                            f"{'an amount' if unit == 'percent' else 'a percentage'}")
    return problems


def direction_problems(sentence: str, n: int, values: dict[str, str]) -> list[str]:
    """``values``: calculation name -> the value code computed ("-6.52%")."""
    problems = []
    plain = re.sub(r"\{(\w+)\}", lambda m: " " * len(m.group()), sentence)
    spans = figure_spans(plain)
    for a, b in zip(spans, spans[1:]):
        between = plain[a.end:b.start]
        if re.search(r"[.;:]", between) or len(between) > 70 or a.negative or b.negative or a.percent != b.percent:
            continue
        if re.search(r"\bfrom\s*$", plain[max(0, a.start - 12):a.start], re.I) and re.search(r"\bto\s*$", between, re.I):
            start, end = a, b                          # "from A ... to B"
        elif re.search(r"\bto\s*$", plain[max(0, a.start - 12):a.start], re.I) and re.search(r"\bfrom\s*$", between, re.I):
            start, end = b, a                          # "to B ... from A"
        else:
            continue
        breaks = list(_CLAUSE_BREAK.finditer(plain[:a.start]))
        lead = plain[breaks[-1].end() if breaks else 0:a.start]   # the clause this "from ... to" belongs to
        words = list(_DIRECTION.finditer(lead))
        if not words:
            continue
        w = words[-1]
        if _NEGATED.search(lead[:w.start()]):
            continue
        up = bool(w.group("up"))
        x, y = start.figure.value, end.figure.value
        if (up and y <= x) or (not up and y >= x):
            problems.append(f"sentence {n} says {w.group().lower()!r}, but the figures go from {x} to {y}; use the "
                            "direction word that matches the change")
    for m in re.finditer(r"\{(\w+)\}", sentence):
        v = values.get(m.group(1))
        if not v or v.lstrip("-").rstrip("%") in ("0", "0.00"):
            continue
        d = _CALC_DIRECTION.search(sentence[max(0, m.start() - 60):m.start()])
        if not d:
            continue
        up = bool(d.group("up") or d.group("upn"))
        if up == v.startswith("-"):
            word = next(g for g in d.groups() if g)
            problems.append(f"sentence {n} says {word.lower()!r}, but {{{m.group(1)}}} is {v}; check the direction "
                            "word, and that a is the later figure and b the earlier one")
    return problems
