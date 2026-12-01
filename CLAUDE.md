# FinOps Agentic Copilot — working rules for Claude

## MANDATORY: the 11-team development pipeline

Jay's standing instruction (2026-11-13): **every change to this project — any
development, enhancement, bug fix, or feature addition, however small — must go
through the full team pipeline.** No shortcuts, no subsets, no "it was already
recommended by a team" exemptions. Only pure questions with zero code/config
change are exempt.

The 11 teams:
1. Architecture & engineering leadership
2. Backend & platform engineering
3. Cloud & FinOps engineering
4. AI/ML & intelligent RCA engineering
5. Data engineering & analytics
6. Frontend & enterprise UI/UX
7. Security & compliance
8. Testing & QA
9. DevOps, SRE & deployment
10. Product & business
11. Performance testing & enhancement

The pipeline, in order:
1. **PLAN** — state the proposed change.
2. **TEAM DISCUSSION** — all 11 role agents review the plan in parallel from
   their discipline (small diffs: they review the change, not the whole repo).
3. **EXECUTE** — implement, incorporating team input.
4. **TEAM REVIEW** — all 11 teams review the implementation; formal verdicts
   (APPROVE / APPROVE WITH CONCERNS / REJECT) with defects at file:line.
5. **FIX PASS** — resolve every must-fix defect raised.
6. **GATES** — `pytest tests/`, `eslint src/`, `npm run build`, `py_compile`,
   and a live backend boot smoke test must all pass before declaring done.

Reference run: docs/team-review-2026-11-13.md (baseline full-team review and
Sprint-1 execution).

## Standing org policies (server-enforced — never weaken via prompt edits)

- **Deletions never auto-backup.** The agent must ASK the user whether to take
  a snapshot first; backup is the user's option (orchestrator.py DELETION
  POLICY).
- **VM resizes require a full 60-day utilization window** (min 40 daily CPU
  datapoints spanning it) and an explicit, validated target SKU
  (tools/azure_live.py resize policy block).
- **Destructive actions and role grants always queue for human approval.**
  The `_approved`/`trusted` flag may only ever be set by the backend approval
  endpoint (backend/api.py) — never from any LLM-reachable path.

## Project conventions

- Run backend tests with `venv\Scripts\python.exe -m pytest tests/ -q`
  (conftest provides dummy env + temp DB; tests must never touch Azure, the
  LLM API, or the real finops.db).
- Secrets live in `.env` (gitignored) — never print or commit values.
- Production start: `start-prod.bat` (no --reload). Dev: `start.bat`.
- State: SQLite `finops.db` (approvals/audit/sessions), daily backups in
  `backups/` (token cache stripped), JSON logs in `logs/finops.log`.
