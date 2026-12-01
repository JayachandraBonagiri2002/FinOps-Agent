# Full-Team End-to-End Review — 2026-11-13

Eleven-role review of the FinOps Agentic Copilot. Each team read the complete
codebase. This document is the consolidated, de-duplicated result.

## Consensus critical findings (multiple teams independently)

### P0-1 — LLM can self-approve destructive actions (`_approved` bypass)
Found by: Backend, AI/ML, Cloud FinOps, Security (CRITICAL).
`utils/llm_client.py:211` passes model-emitted tool arguments verbatim to
`execute_tool`; every gate trusts `args.get("_approved")`. A hallucinated or
prompt-injected `"_approved": true` executes deletes/resizes/role-grants with
no human approval. Fix: strip underscore-prefixed keys at the dispatch
boundary; pass approval as a server-only parameter from `backend/api.py`;
set `additionalProperties: false` (strict) on all tool schemas.

### P0-2 — Cross-user data leakage via global caches
Found by: Data, Backend, Architecture, Security, Performance.
`_COST_CACHE` (tools/azure_live.py:181) is keyed by tool+args only and
`_dashboard_cache` (backend/api.py:317) is one global dict — in Entra
multi-user mode, user A's cost data is served to user B for the TTL.
Also: global `tool_calls_log` exposed to all users via /api/trace;
`SUBSCRIPTION_NAMES.update()` mutates a module global from user context.
Fix: key all caches/trace by (user identity, subscription scope); evict
expired entries.

### P0-3 — Tool timeouts don't actually free threads
Found by: Performance, Backend.
`with ThreadPoolExecutor(...)` at tools/azure_live.py:237 blocks on
`shutdown(wait=True)` — a "timed out" snapshot still holds the request
thread up to 900s. ~10–15 concurrent chats starve the entire API (sync
endpoints, ~40-thread AnyIO pool). Fix: shared bounded executor with
non-blocking detach; async/background execution for approvals and scans.

### P0-4 — Operational safety net missing
Found by: DevOps.
No backup of finops.db (the audit trail for destructive actions), plaintext
secrets in .env, no process supervision (start.bat + --reload), no CI.

## High-priority findings

- **Prompt injection surface** (Security HIGH): Azure resource names/tags/KQL
  rows flow into the LLM without delimiting or an untrusted-data rule;
  auto-executed actions (tags, non-prod auto-shutdown) are drivable.
- **Refresh tokens plaintext at rest** (Security HIGH): auth_sessions.token_cache
  unencrypted; no server-side session expiry.
- **Currency mixing** (Data P0): costs summed across subscriptions regardless
  of currency; currency label taken from first row.
- **No Cost Management pagination** (FinOps P1): large subscriptions silently
  truncate (~1000 rows) → undercounted spend.
- **resize_vm defaults to Standard_D2s_v3 if size omitted** (FinOps P0);
  no SKU availability validation, no restart warning.
- **Fabricated KPIs** (Data/FinOps/Product): dashboard potential_savings =
  12% constant; anomaly savings = 30% heuristic. Replace with computed
  figures (disk GB × SKU price, idle run-rate) or label as estimates.
- **Week-over-week windows asymmetric + partial-day biased** (Data P1):
  array-position slicing, today-inclusive 8-vs-7-day comparison.
- **Approval workflow gaps** (Product/Frontend/Security): no requester shown
  on approval cards, no notifications (approvals rot), any user can approve
  their own request (no separation of duties).
- **Session expiry UX** (Frontend P0): 401 handled only in chat; expired
  sessions degrade silently elsewhere.
- **ECharts invisible to screen readers** (Frontend P0): no aria/table fallback.
- **History loses tool evidence; no telemetry/eval set** (AI/ML P1):
  follow-up questions re-query or hallucinate; no token/latency logging.
- **Truncation allowlist drops `error` (singular)** (AI/ML P1) — model can
  summarize partial data as success; `top_increases` sliced without list
  check (QA — latent TypeError); unhandled `json.loads` of malformed LLM
  args can 500 the chat (QA); unescaped quote in ARM `name eq '...'` filter.
- **God module** (Architecture P1): tools/azure_live.py ~2,800 lines;
  schema/live/demo in three distant files per tool.
- **No cost-history store** (Data P1): every question re-queries Azure;
  self-inflicted 429s; no long-term trends. Build nightly ingestion into
  SQLite with rollups.
- **No savings ledger** (Product #1): actions are logged but never verified
  against realized cost reduction — the ROI story is asserted, not measured.

## Per-team verdict (one line each)
1. Architecture: strong safety/credential design; god module + in-memory state cap scalability; split + scope caches first.
2. Backend: auth and approval race-safety sound; _approved bypass, cache leaks, thread starvation are the debt.
3. Cloud FinOps: honest data handling and 429 hygiene; fix resize/pagination/invented savings; add Advisor/RI/budgets.
4. AI/ML: disciplined loop and truncation; close _approved, fix prompt rule conflicts, add telemetry + real RCA tool (resourcechanges).
5. Data: sound anomaly core; currency mixing + cache leaks + window math need fixing; build the cost pipeline.
6. Frontend: genuine design system and a11y intent; session-expiry handling, chart a11y, approval requester info missing.
7. Security: approval replay-from-stored-args and per-user RBAC are real strengths; CRITICAL _approved bypass; encrypt tokens; prompt-injection hardening.
8. QA: ~2% of risk surface tested; pure-function units first (approval state machine, truncation); then mocked remediation matrix + TestClient.
9. DevOps: prototype-plus; backup finops.db, service supervision, logging, CI this week; containerize later; don't over-engineer.
10. Product: the wedge is approval-gated execution under the user's own RBAC; build the savings ledger + notifications + scheduled scans to prove ROI.
11. Performance: chat turn worst case ~900s+; cache clients, fix executor shutdown, async endpoints, parallelize dashboard, code-split frontend.

## Unified execution plan

**Sprint 1 — Safety & correctness (do before any second user signs in)**
1. Strip `_`-keys from LLM args + server-only approved param + strict schemas (hours)
2. Scope caches/trace per user+subscription; drop global merges (0.5–1 day)
3. Fix executor shutdown blocking; shared bounded executor (0.5 day)
4. Currency-aware aggregation; pagination in cost queries (1–2 days)
5. resize_vm hardening; label heuristic KPIs as estimates (0.5 day)
6. finops.db nightly backup; Windows service; structured logging; GitHub Actions CI with the Day-1 pure-function test suite (1–2 days)

**Sprint 2 — Trust & multi-user**
Session expiry UX + 401 wrapper; requester on approvals + separation of duties + Teams/email notification; encrypt token cache + session TTL; prompt-injection delimiters; telemetry to SQLite; window-math fixes; remediation test matrix.

**Sprint 3 — Product value**
Savings ledger (verify realized savings 30 days post-action); scheduled scans + weekly report; cost-history pipeline; Advisor/RI integration; async approval execution; dashboard parallelization; frontend code-split.

**Later (only when justified)**: azure_live.py package split; containerization + Key Vault; multi-cloud seam.
