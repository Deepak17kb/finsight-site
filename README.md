---
title: FinSight
emoji: 📊
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
short_description: Multi-agent research copilot that verifies every figure
---

# FinSight (hosted demo)

A multi-agent research copilot for 26 Indian IT, AI and fintech companies. A Planner routes each question to a
Quant Agent (read-only SQL on point-in-time financial data) and a Model Agent (governance red flags, results
event study). A Writer drafts the answer, and a Verifier written in code checks every figure against the tool
outputs before anything is shown. If nothing can be verified, FinSight declines to answer.

**What this demo includes:** financial figures (exchange XBRL filings, cross-checked against annual reports),
daily prices and governance data (shareholding, pledges, auditors, board) for all 26 companies.

**What it leaves out:** document search over annual reports and earnings-call transcripts runs only in the full
local system. Questions about management commentary are declined here, and the answer says why.

- Pages: Ask (live agent trace, every figure highlighted and tied to its source), Companies, Screener,
  Data quality (XBRL vs annual-report reconciliation and the filing errors it caught), Red-team tests, Methodology.
- LLMs: Gemini, with Groq as the fallback (free tiers). Questions are capped at 30 an hour across all visitors.
- Each answer is stored with its plan, SQL and model versions, and can be replayed.
- Data is a snapshot; the date is shown on each company page.
- Not investment advice.
