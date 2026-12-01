"""
FinOps Agentic Copilot — FastAPI Backend
Exposes the orchestrator, tools, and dashboard data as REST endpoints.
"""
import sys
import os
import json
import subprocess
from pathlib import Path
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel
from typing import Optional
from urllib.parse import quote

# Add project root to path so we can import existing modules
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

import hmac
import threading
import time as _api_time_mod
import uuid as _uuid_mod

from orchestrator import run_conversational, run_autonomous_pipeline
from tools.executor import execute_tool, LIVE_MODE
from utils import store
from utils.applog import get_logger
from utils.auth_context import set_user_context, get_user_context, current_user_label
from backend import auth as entra
from backend import security as websec

log = get_logger("api")

app = FastAPI(title="FinOps Agentic Copilot API", version="2.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Optional API-key gate: set FINOPS_API_KEY in .env to require the
# X-API-Key header on all /api/ endpoints (except health).
_API_KEY = os.getenv("FINOPS_API_KEY", "").strip()

# Paths reachable without a login (health check + the auth flow itself)
_PUBLIC_API_PATHS = {"/api/health"}

# In-process, per-user sliding-window limiter (resets on restart; single-node)
_rate_limiter = websec.RateLimiter()

# Admins (token-usage page): comma-separated UPNs in .env. Validated at
# startup; exact case-insensitive match, server-side only.
_ADMIN_UPNS = websec.parse_admin_upns(os.getenv("FINOPS_ADMIN_UPNS", ""))


def _is_admin(ctx) -> bool:
    """Entra mode: signed-in UPN must be in the allowlist. Legacy CLI mode
    (no Entra auth configured): machine-local, single-user trust boundary —
    the one local user is the admin."""
    if not entra.AUTH_ENABLED:
        return True
    return websec.is_admin_upn((ctx or {}).get("upn", ""), _ADMIN_UPNS)


# Middleware order (FastAPI: last-registered runs OUTERMOST):
#   security_headers_middleware (outer — stamps headers on EVERY response,
#   including the 401/403/429 early returns below)
#     -> auth_middleware: OPTIONS pass -> API-key gate -> session lookup
#        -> CSRF header check -> auth 401 -> rate limit 429 -> dispatch
@app.middleware("http")
async def auth_middleware(request, call_next):
    path = request.url.path

    # CORS preflights carry no credentials by design — let CORSMiddleware answer
    if request.method == "OPTIONS":
        return await call_next(request)

    # /api/auth/* is exempt from the API-key gate: login/callback are browser
    # redirects that cannot send headers (the key gate would brick Entra sign-in)
    if (_API_KEY and path.startswith("/api/")
            and path not in _PUBLIC_API_PATHS and not path.startswith("/api/auth/")):
        # constant-time compare — string == leaks timing
        if not hmac.compare_digest(request.headers.get("X-API-Key", ""), _API_KEY):
            return JSONResponse(status_code=401, content={"detail": "Missing or invalid X-API-Key header"})

    user_ctx = None
    session_cookie = request.cookies.get(entra.SESSION_COOKIE)
    if entra.AUTH_ENABLED:
        if session_cookie:
            user_ctx = entra.build_user_context(session_cookie)

        # CSRF defense-in-depth: cookie-authenticated writes must carry the
        # custom header (cross-site forms can't set one; cross-origin fetch
        # with it fails our CORS preflight). Covers /api/auth/logout and
        # /api/auth/subscription too — only the GET login/callback redirects
        # are exempt. X-API-Key clients (no cookie) are unaffected.
        if websec.csrf_reject(request.method, path, bool(session_cookie),
                              request.headers.get(websec.CSRF_HEADER, "")):
            return JSONResponse(status_code=403, content={
                "detail": "Missing X-Requested-With header (cross-site request blocked)."})

        # Everything except health + the auth flow requires a signed-in user
        if (user_ctx is None and path.startswith("/api/")
                and path not in _PUBLIC_API_PATHS and not path.startswith("/api/auth/")):
            return JSONResponse(status_code=401, content={"detail": "Not signed in. Log in with your Microsoft account."})

    # Rate limit AFTER identity resolution (keyed by UPN when signed in, else
    # the real client socket IP — never spoofable forwarded headers). A rare
    # request with no client socket gets a unique key so one malformed source
    # can't exhaust a shared bucket for everyone (backend-team review).
    identity = (user_ctx or {}).get("upn") or (
        request.client.host if request.client else f"noclient-{_uuid_mod.uuid4().hex[:8]}")
    allowed, retry_after = _rate_limiter.check(path, identity)
    if not allowed:
        log.warning("rate_limit_exceeded", extra={"evt": {
            "path": path, "user": identity, "retry_after_s": retry_after}})
        return JSONResponse(
            status_code=429,
            content={"detail": f"Too many requests. Please wait {retry_after} seconds and try again."},
            headers={"Retry-After": str(retry_after)},
        )

    # Set per-request user context BEFORE dispatch so the tool layer (and its
    # worker threads) run Azure calls with this user's credential.
    set_user_context(user_ctx)

    request_id = _uuid_mod.uuid4().hex[:12]
    started = _api_time_mod.time()
    response = await call_next(request)
    if path.startswith("/api/"):
        log.info("request", extra={"evt": {
            "req_id": request_id,
            "method": request.method,
            "path": path,
            "status": response.status_code,
            "ms": round((_api_time_mod.time() - started) * 1000),
            "user": (user_ctx or {}).get("upn") or "local-cli-user",
        }})
    response.headers["X-Request-ID"] = request_id
    return response


# Registered AFTER auth_middleware => runs OUTERMOST: stamps security headers
# on every response, including the 401/403/429 early returns above.
@app.middleware("http")
async def security_headers_middleware(request, call_next):
    response = await call_next(request)
    for name, value in websec.security_headers_for(request.url.path).items():
        response.headers.setdefault(name, value)
    return response


# Per-conversation chat history (keyed by conversation_id from the client)
conversations: dict = {}
MAX_HISTORY_MESSAGES = 24  # keep the last N messages per conversation to bound token cost
MAX_CONVERSATIONS = 200    # cap total conversations held in memory

# Tool-call trace, SCOPED PER USER — one user must never see (or wipe)
# another user's tool activity. Capped per user AND across users.
tool_calls_logs: dict = {}
MAX_TRACE_ENTRIES = 500
MAX_TRACE_USERS = 100

# Guards the in-memory dicts: sync endpoints run concurrently in the threadpool
_state_lock = threading.Lock()


def _trace_for_user() -> list:
    user = current_user_label()
    with _state_lock:
        if user not in tool_calls_logs and len(tool_calls_logs) >= MAX_TRACE_USERS:
            try:
                tool_calls_logs.pop(next(iter(tool_calls_logs)))
            except (StopIteration, KeyError):
                pass
        return tool_calls_logs.setdefault(user, [])


def _extend_trace(calls):
    trace = _trace_for_user()
    with _state_lock:
        trace.extend(calls or [])
        del trace[:-MAX_TRACE_ENTRIES]


def _remember_conversation(conv_id: str, history: list):
    with _state_lock:
        # pop-then-set = LRU: the most active conversation moves to the back,
        # so FIFO eviction removes the least recently used, not the oldest-created
        conversations.pop(conv_id, None)
        conversations[conv_id] = history[-MAX_HISTORY_MESSAGES:]
        while len(conversations) > MAX_CONVERSATIONS:
            try:
                conversations.pop(next(iter(conversations)))
            except (StopIteration, KeyError):
                break


class ChatRequest(BaseModel):
    message: str
    conversation_id: Optional[str] = None


class ApprovalAction(BaseModel):
    id: str
    action: str  # "approve" or "reject"


@app.get("/api/health")
def health():
    return {"status": "ok", "live_mode": LIVE_MODE, "auth_enabled": entra.AUTH_ENABLED,
            "timestamp": datetime.now(timezone.utc).isoformat()}


# ---- Microsoft Entra ID authentication ----

class SubscriptionSelect(BaseModel):
    subscription: str  # subscription name, ID, or "all"


@app.get("/api/auth/login")
def auth_login():
    if not entra.AUTH_ENABLED:
        raise HTTPException(status_code=400, detail="Entra authentication is not configured (set ENTRA_* in .env)")
    return RedirectResponse(entra.initiate_login())


@app.get("/api/auth/callback")
def auth_callback(request: Request):
    session_id, error = entra.complete_login(dict(request.query_params))
    if error:
        return RedirectResponse(f"{entra.FRONTEND_URL}/?login_error={quote(error[:200])}")
    resp = RedirectResponse(entra.FRONTEND_URL)
    resp.set_cookie(
        entra.SESSION_COOKIE, session_id,
        httponly=True, samesite="lax", max_age=7 * 86400,
        # HTTPS-only cookie, opt-in: prod currently serves http://localhost,
        # so default off. Set FINOPS_COOKIE_SECURE=1 once behind TLS.
        secure=os.getenv("FINOPS_COOKIE_SECURE", "").strip() == "1",
    )
    return resp


@app.get("/api/auth/me")
def auth_me():
    if not entra.AUTH_ENABLED:
        return {
            "auth_enabled": False, "authenticated": True,
            "name": "Local CLI session", "upn": "",
            "subscriptions": [], "selected_subscription": "all",
            "is_admin": True,  # machine-local single-user mode
        }
    ctx = get_user_context()
    if not ctx:
        return {"auth_enabled": True, "authenticated": False}
    return {
        "auth_enabled": True,
        "authenticated": True,
        "name": ctx["name"],
        "upn": ctx["upn"],
        "subscriptions": [{"id": sid, "name": name} for sid, name in ctx["subscriptions"].items()],
        "selected_subscription": ctx["selected_subscription"],
        # Informational for the UI only — /api/usage/tokens re-checks server-side
        "is_admin": _is_admin(ctx),
    }


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    session_id = request.cookies.get(entra.SESSION_COOKIE)
    if session_id:
        entra.logout(session_id)
    resp = JSONResponse({"status": "logged_out"})
    resp.delete_cookie(entra.SESSION_COOKIE)
    return resp


@app.post("/api/auth/subscription")
def auth_select_subscription(req: SubscriptionSelect):
    ctx = get_user_context()
    if not ctx:
        raise HTTPException(status_code=401, detail="Not signed in")
    choice = req.subscription.strip() or "all"
    if choice != "all":
        known = ctx["subscriptions"]
        if not any(choice.lower() == sid.lower() or choice.lower() in name.lower()
                   for sid, name in known.items()):
            raise HTTPException(status_code=404, detail=f"Subscription '{choice}' is not in your accessible list")
    store.set_session_selected_subscription(ctx["session_id"], choice)
    store.audit("subscription_selected", f"{ctx['upn']} -> {choice}")
    return {"status": "ok", "selected_subscription": choice}


@app.post("/api/auth/refresh-subscriptions")
def auth_refresh_subscriptions():
    ctx = get_user_context()
    if not ctx:
        raise HTTPException(status_code=401, detail="Not signed in")
    subs = entra.refresh_session_subscriptions(ctx["session_id"])
    return {"subscriptions": [{"id": sid, "name": name} for sid, name in subs.items()]}


@app.get("/api/status")
def status():
    return {
        "live_mode": LIVE_MODE,
        "subscription_id": os.getenv("AZURE_SUBSCRIPTION_ID", "")[:8] + "..." if os.getenv("AZURE_SUBSCRIPTION_ID") else None,
        "tool_calls_count": len(_trace_for_user()),
        "executed_actions": store.count_executed(),
        "pending_approvals": store.count_pending(),
    }


@app.get("/api/subscriptions")
def get_subscriptions():
    options = [{"name": "All Subscriptions", "value": "all"}]
    # Signed-in user: list THEIR subscriptions (from their ARM token)
    ctx = get_user_context()
    if ctx:
        for sid, name in ctx["subscriptions"].items():
            options.append({"name": name, "value": name})
        return {"subscriptions": options}
    if LIVE_MODE:
        try:
            result = subprocess.run(
                ["cmd", "/c", "az", "account", "list", "--query", "[].{id:id, name:name, state:state}", "-o", "json"],
                capture_output=True, text=True, timeout=15,
            )
            if result.returncode == 0:
                all_subs = json.loads(result.stdout)
                for sub in all_subs:
                    if sub.get("state") == "Enabled":
                        options.append({"name": sub["name"], "value": sub["name"]})
        except Exception:
            pass
    return {"subscriptions": options}


@app.post("/api/chat")
def chat(req: ChatRequest):
    # Conversations are isolated per signed-in user
    conv_id = f"{current_user_label()}:{req.conversation_id or 'default'}"
    history = conversations.get(conv_id, [])
    try:
        response, tool_calls, history = run_conversational(req.message, history)
        # Trim so long chats don't grow tokens without bound
        _remember_conversation(conv_id, history)
        _extend_trace(tool_calls)
        return {
            "response": response,
            "tool_calls": tool_calls,
            "tool_calls_count": len(tool_calls),
            "reasoning_steps": len(set(t["iteration"] for t in tool_calls)) if tool_calls else 0,
        }
    except Exception as e:
        error_msg = str(e)
        if "429" in error_msg or "rate" in error_msg.lower():
            raise HTTPException(status_code=429, detail="Azure APIs are rate-limited right now. Please wait 30 seconds and try again.")
        raise HTTPException(status_code=500, detail=f"Something went wrong: {error_msg[:200]}")


@app.post("/api/scan")
def full_scan():
    try:
        result = run_autonomous_pipeline()
        _extend_trace(result["tool_calls"])
        return {
            "response": result["response"],
            "tool_calls": result["tool_calls"],
            "iterations": result["iterations"],
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/approvals")
def get_approvals():
    return {"approvals": store.list_pending_approvals()}


@app.post("/api/approvals/action")
def handle_approval(req: ApprovalAction):
    """Approve or reject by stable approval ID (never by list index — the
    queue can change between the UI fetching it and the user clicking)."""
    approval = store.get_approval(req.id)
    if not approval or approval.get("status") != "pending":
        raise HTTPException(status_code=404, detail="Approval not found or already resolved")

    if req.action == "approve":
        # Mark resolved FIRST so a double-click can't execute twice.
        # resolved_by is the real signed-in user — and execution below runs
        # with THEIR credential, so Azure enforces the approver's permissions.
        if not store.resolve_approval(req.id, "approved", resolved_by=current_user_label()):
            raise HTTPException(status_code=409, detail="Approval was already resolved")

        try:
            stored_args = json.loads(approval.get("arguments") or "{}")
        except json.JSONDecodeError:
            stored_args = {}

        tool_name = approval.get("tool") or "execute_remediation"
        # _approved is the internal flag the tool layer requires for execution.
        # trusted=True is ONLY legal here: the LLM path strips underscore keys
        # and calls execute_tool untrusted, so a model can never self-approve.
        try:
            result = execute_tool(tool_name, {**stored_args, "_approved": True}, trusted=True)
        except Exception as e:
            # The approval is already resolved — record the failure instead of
            # leaving an "approved" row with no outcome and a raw 500.
            failure = f"EXECUTION FAILED: {str(e)[:300]}"
            store.set_approval_result(req.id, failure)
            store.audit("approval_execution_failed", f"{req.id}: {failure}")
            log.error("approval_execution_failed", extra={"evt": {"approval_id": req.id, "err": str(e)[:200]}})
            raise HTTPException(status_code=502, detail=f"Approved, but execution failed: {str(e)[:200]}. Check the resource state before retrying.")
        log.info("approval_executed", extra={"evt": {
            "approval_id": req.id, "tool": tool_name,
            "action": approval.get("action"), "by": current_user_label(),
        }})

        try:
            result_data = json.loads(result)
        except json.JSONDecodeError:
            result_data = {"raw": result[:500]}
        store.set_approval_result(req.id, result[:1000])
        return {"status": "approved", "result": result_data}

    elif req.action == "reject":
        if not store.resolve_approval(req.id, "rejected", resolved_by=current_user_label()):
            raise HTTPException(status_code=409, detail="Approval was already resolved")
        return {"status": "rejected"}

    else:
        raise HTTPException(status_code=400, detail="Invalid action. Use 'approve' or 'reject'.")


@app.get("/api/usage/tokens")
def get_token_usage():
    """Per-user OVERALL LLM token totals (no per-task breakdown by design).
    Admin-only in Entra mode (FINOPS_ADMIN_UPNS); open in legacy CLI mode
    (machine-local trust boundary). The write path is server-side only
    (llm_client) — no API can inflate these numbers."""
    if not _is_admin(get_user_context()):
        raise HTTPException(status_code=403, detail="Admin access required. Ask the operator to add your UPN to FINOPS_ADMIN_UPNS.")
    rows = store.list_token_usage()
    return {"users": [{
        "upn": r["upn"],
        "prompt_tokens": r["prompt_tokens"],
        "completion_tokens": r["completion_tokens"],
        "total_tokens": r["prompt_tokens"] + r["completion_tokens"],
        "since": r["created_at"],
        "last_active": r["updated_at"],
    } for r in rows]}


@app.get("/api/trace")
def get_trace():
    trace = _trace_for_user()
    return {
        "tool_calls": trace,
        "total_calls": len(trace),
        "iterations": len(set(t["iteration"] for t in trace)) if trace else 0,
    }


@app.delete("/api/trace")
def clear_trace():
    tool_calls_logs.pop(current_user_label(), None)
    return {"status": "cleared"}


import time as _api_time

# Dashboard cache is PER USER + SUBSCRIPTION SCOPE — a global cache served
# one user's cost data to the next user for the TTL.
_dashboard_caches: dict = {}
_DASHBOARD_CACHE_TTL = 120  # 2 minutes


def _dashboard_cache_key() -> str:
    ctx = get_user_context()
    if ctx:
        return f"{ctx.get('upn', '')}|{ctx.get('selected_subscription', 'all')}"
    return "cli"


def _dashboard_cache_get():
    with _state_lock:
        entry = _dashboard_caches.get(_dashboard_cache_key())
        if entry and (_api_time.time() - entry["ts"]) < _DASHBOARD_CACHE_TTL:
            return entry["data"]
    return None


def _dashboard_cache_put(data):
    now = _api_time.time()
    with _state_lock:
        for key in [k for k, v in _dashboard_caches.items() if now - v["ts"] >= _DASHBOARD_CACHE_TTL]:
            _dashboard_caches.pop(key, None)
        _dashboard_caches[_dashboard_cache_key()] = {"data": data, "ts": now}


def _dashboard_cache_stale():
    with _state_lock:
        entry = _dashboard_caches.get(_dashboard_cache_key())
        return entry["data"] if entry else None


@app.on_event("startup")
def _startup_tasks():
    # Daily DB backup runs at app startup (not module import, so tests and
    # scripts never write backups)
    store.backup_db()
    # Admin allowlist visibility: an empty list in Entra mode means the Usage
    # page is reachable by nobody — worth one startup log line.
    if entra.AUTH_ENABLED:
        log.info("admin_upns_loaded", extra={"evt": {"count": len(_ADMIN_UPNS)}})
    # Report jobs die with the process — mark interrupted runs failed
    store.sweep_orphaned_report_runs()


# ---- Utilisation reports ----

class ReportRunRequest(BaseModel):
    month: str                       # strictly "YYYY-MM" (validated server-side)
    environments: Optional[list] = None


@app.post("/api/reports/utilisation", status_code=202)
def create_utilisation_report(req: ReportRunRequest):
    import re as _re
    if not _re.fullmatch(r"\d{4}-\d{2}", req.month or ""):
        raise HTTPException(status_code=400, detail="month must be 'YYYY-MM'")
    from services.reporting import runner as report_runner
    try:
        run_id = report_runner.start_run(req.month, req.environments)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)[:300])
    return {"run_id": run_id, "status": "queued"}


@app.get("/api/reports/runs")
def list_reports():
    return {"runs": store.list_report_runs()}


@app.get("/api/reports/runs/{run_id}")
def get_report(run_id: str):
    run = store.get_report_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@app.get("/api/reports/runs/{run_id}/download")
def download_report(run_id: str, file: str = "docx"):
    """Serves ONLY artifact paths registered in the run row; the path is then
    verified to live inside the reports root (no user-controlled paths).
    Owner-scoped: reports expose infra topology — 404 for non-owners."""
    run = store.get_report_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.get("requested_by") and run["requested_by"] != current_user_label():
        raise HTTPException(status_code=404, detail="Run not found")
    if file not in ("docx", "pdf"):
        raise HTTPException(status_code=400, detail="file must be docx or pdf")
    artifacts = run.get("artifacts") or {}
    path = artifacts.get(file)
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"No {file} artifact for this run")
    from services.reporting.runner import REPORTS_ROOT
    resolved = Path(path).resolve()
    if not str(resolved).startswith(str(Path(REPORTS_ROOT).resolve())):
        raise HTTPException(status_code=404, detail="Run not found")
    filename = f"Utilisation_Report_{run.get('month', 'report')}.{file}"
    return FileResponse(str(resolved), filename=filename)


@app.get("/api/dashboard")
def get_dashboard():
    """Fetch LIVE dashboard data from Azure Cost Management API."""
    if not LIVE_MODE:
        return _get_dashboard_from_csv()

    # Return cached dashboard if fresh (prevents rate-limiting)
    cached = _dashboard_cache_get()
    if cached:
        return cached

    try:
        # Current week costs by service
        current_week_result = json.loads(execute_tool("query_cost_data", {
            "time_range": "last_7_days",
            "group_by": "service",
        }))

        _api_time.sleep(2)  # Stagger to avoid 429

        # Last 3 weeks daily trend (raw data grouped by resource with dates)
        trend_result = json.loads(execute_tool("query_cost_data", {
            "time_range": "last_30_days",
            "group_by": "resource",
        }))

        _api_time.sleep(2)  # Stagger to avoid 429

        # Current week by resource
        resource_result = json.loads(execute_tool("query_cost_data", {
            "time_range": "last_7_days",
            "group_by": "resource",
        }))

        total_weekly = current_week_result.get("summary", {}).get("total_cost", 0)
        potential_savings = total_weekly * 0.12 / 7 * 30

        # Build daily trend: aggregate costs by date
        daily_costs = {}
        trend_data = trend_result.get("data", [])
        for item in trend_data:
            date_raw = item.get("UsageDate", item.get("date", ""))
            cost = item.get("Cost", item.get("cost", 0))
            # Handle integer date format (20260610) or string
            if isinstance(date_raw, int):
                date_str = f"{str(date_raw)[:4]}-{str(date_raw)[4:6]}-{str(date_raw)[6:8]}"
            else:
                date_str = str(date_raw)[:10]
            if date_str and cost:
                daily_costs[date_str] = daily_costs.get(date_str, 0) + float(cost)

        daily_trend = sorted(
            [{"date": d, "cost": round(c, 2)} for d, c in daily_costs.items()],
            key=lambda x: x["date"]
        )[-21:]  # Last 21 days

        # Week-over-week change on COMPLETE days only (today is partial and
        # would bias "this week" low), symmetric 7-day windows by date.
        _today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        complete_days = [d for d in daily_trend if d["date"] < _today_str]
        if len(complete_days) >= 14:
            this_week_total = sum(d["cost"] for d in complete_days[-7:])
            prev_week_total = sum(d["cost"] for d in complete_days[-14:-7])
            change = ((this_week_total - prev_week_total) / prev_week_total * 100) if prev_week_total > 0 else 0
        else:
            change = 0

        # Build by-service breakdown
        current_data = current_week_result.get("data", [])
        service_costs = {}
        for item in current_data:
            svc = item.get("ServiceName", item.get("service", "Other"))
            cost = item.get("Cost", item.get("cost", 0))
            if svc and cost:
                service_costs[svc] = service_costs.get(svc, 0) + float(cost)

        top_services = sorted(service_costs.items(), key=lambda x: x[1], reverse=True)[:8]
        by_environment = [{"environment": svc, "cost": round(cost, 2)} for svc, cost in top_services]

        # By resource (top spenders this week)
        resource_data = resource_result.get("data", [])
        resource_costs = {}
        for item in resource_data:
            # Extract resource name from ResourceId or use name fields
            name = item.get("ResourceName", "")
            if not name:
                rid = item.get("ResourceId", "")
                name = rid.split("/")[-1] if rid else ""
            cost = item.get("Cost", item.get("cost", 0))
            if name and cost:
                resource_costs[name] = resource_costs.get(name, 0) + float(cost)

        top_resources = sorted(resource_costs.items(), key=lambda x: x[1], reverse=True)[:10]
        by_resource = [{"resource": name, "cost": round(cost, 2)} for name, cost in top_resources]

        # Week-over-week comparison per resource (from daily data).
        # Real calendar dates, complete days only, symmetric 7-day windows:
        # this week = [now-7d, today), last week = [now-14d, now-7d).
        _now = datetime.now(timezone.utc)
        today_str = _now.strftime("%Y-%m-%d")
        week_ago = (_now - timedelta(days=7)).strftime("%Y-%m-%d")
        two_weeks_ago = (_now - timedelta(days=14)).strftime("%Y-%m-%d")
        resource_this_week = {}
        resource_last_week = {}
        for item in trend_data:
            date_raw = item.get("UsageDate", "")
            if isinstance(date_raw, int):
                date_str = f"{str(date_raw)[:4]}-{str(date_raw)[4:6]}-{str(date_raw)[6:8]}"
            else:
                date_str = str(date_raw)[:10]

            name = item.get("ResourceName", "")
            if not name:
                rid = item.get("ResourceId", "")
                name = rid.split("/")[-1] if rid else ""
            cost = float(item.get("Cost", item.get("cost", 0)) or 0)

            if not name or not date_str:
                continue

            if week_ago <= date_str < today_str:
                resource_this_week[name] = resource_this_week.get(name, 0) + cost
            elif two_weeks_ago <= date_str < week_ago:
                resource_last_week[name] = resource_last_week.get(name, 0) + cost

        comparison = []
        top_comparison_resources = sorted(resource_this_week.items(), key=lambda x: x[1], reverse=True)[:15]
        for name, this_cost in top_comparison_resources:
            last_cost = resource_last_week.get(name, 0)
            pct = ((this_cost - last_cost) / last_cost * 100) if last_cost > 0 else (100 if this_cost > 0 else 0)
            comparison.append({
                "resource": name,
                "this_week": round(this_cost, 2),
                "last_week": round(last_cost, 2),
                "change_pct": round(pct, 1),
            })

        result = {
            "kpis": {
                "weekly_spend": round(total_weekly, 2),
                "monthly_projection": round(total_weekly / 7 * 30, 2),
                "resources_tracked": len(resource_costs),
                "potential_savings": round(potential_savings, 2),
                # Honesty: this figure is a heuristic, not a computed saving —
                # the UI must label it as an estimate.
                "potential_savings_basis": "heuristic estimate (12% of spend)",
                "change_pct": round(change, 1),
                "currency": current_week_result.get("summary", {}).get("currency", "unknown"),
                "currency_warning": current_week_result.get("currency_warning"),
                # ALL three queries feed the dashboard — a failure in any of
                # them means the numbers may undercount
                "data_incomplete": bool(
                    current_week_result.get("errors")
                    or trend_result.get("errors")
                    or resource_result.get("errors")
                ),
            },
            "daily_trend": daily_trend,
            "by_environment": by_environment,
            "by_resource": by_resource,
            "usage_hours": [],
            "comparison": comparison,
        }
        # Cache the result (per user + subscription scope)
        _dashboard_cache_put(result)
        return result
    except Exception as e:
        # NEVER silently fall back to demo CSV data in live mode — serve stale
        # cache (this user's own) if we have it, else report honestly.
        stale_data = _dashboard_cache_stale()
        if stale_data:
            stale = dict(stale_data)
            stale["stale"] = True
            stale["note"] = f"Live refresh failed ({str(e)[:120]}); showing last cached data."
            return stale
        raise HTTPException(status_code=502, detail=f"Azure cost query failed: {str(e)[:200]}")


def _get_dashboard_from_csv():
    """Demo mode only: Load dashboard from CSV files."""
    import pandas as pd
    data_dir = Path(__file__).resolve().parent.parent / "data"
    if not (data_dir / "azure_cost_export.csv").exists():
        raise HTTPException(
            status_code=503,
            detail="Demo CSV data not found (data/azure_cost_export.csv). Set AZURE_SUBSCRIPTION_ID in .env to use live mode.",
        )
    try:
        df = pd.read_csv(data_dir / "azure_cost_export.csv")
        df_hist = pd.read_csv(data_dir / "azure_cost_history.csv")
        df_all = pd.concat([df_hist, df], ignore_index=True)
        df_all["UsageDate"] = pd.to_datetime(df_all["UsageDate"])

        total_weekly = float(df["CostINR"].sum())
        total_prev = float(df_hist[df_hist["UsageDate"] >= "2026-05-25"]["CostINR"].sum())
        change = ((total_weekly - total_prev) / total_prev * 100) if total_prev > 0 else 0

        non_prod_df = df[df["Tags_Environment"].isin(["Development", "Staging"])]
        overrun_hours = non_prod_df["UsageHours"].clip(upper=24) - 12
        overrun_hours = overrun_hours.clip(lower=0)
        hourly_rate = non_prod_df["CostINR"] / non_prod_df["UsageHours"].replace(0, 1)
        auto_shutdown_savings = float((overrun_hours * hourly_rate).sum() / 7 * 30)
        idle_resource_savings = float(total_weekly * 0.08 / 7 * 30)
        potential_savings = auto_shutdown_savings + idle_resource_savings

        daily = df_all.groupby(df_all["UsageDate"].dt.strftime("%Y-%m-%d"))["CostINR"].sum().reset_index()
        daily.columns = ["date", "cost"]
        env_data = df.groupby("Tags_Environment")["CostINR"].sum().reset_index()
        env_data.columns = ["environment", "cost"]
        res_data = df.groupby("ResourceName")["CostINR"].sum().reset_index().sort_values("CostINR", ascending=False)
        res_data.columns = ["resource", "cost"]
        non_prod = df[df["Tags_Environment"].isin(["Development", "Staging"])]
        usage = non_prod.groupby("ResourceName")["UsageHours"].mean().reset_index()
        usage.columns = ["resource", "hours"]
        current_week = df.groupby("ResourceName")["CostINR"].sum().reset_index()
        current_week.columns = ["resource", "this_week"]
        prev_week = df_hist[df_hist["UsageDate"] >= "2026-05-25"].groupby("ResourceName")["CostINR"].sum().reset_index()
        prev_week.columns = ["resource", "last_week"]
        comparison = current_week.merge(prev_week, on="resource", how="outer").fillna(0)
        comparison["change_pct"] = ((comparison["this_week"] - comparison["last_week"]) / comparison["last_week"] * 100).round(1)
        comparison["change_pct"] = comparison["change_pct"].replace([float('inf'), float('-inf')], 100)

        return {
            "kpis": {
                "weekly_spend": total_weekly,
                "monthly_projection": total_weekly / 7 * 30,
                "resources_tracked": int(df["ResourceName"].nunique()),
                "potential_savings": potential_savings,
                "potential_savings_basis": "demo estimate",
                "change_pct": round(change, 1),
                "currency": "INR",
                "currency_warning": None,
                "data_incomplete": False,
            },
            "daily_trend": daily.to_dict(orient="records"),
            "by_environment": env_data.to_dict(orient="records"),
            "by_resource": res_data.to_dict(orient="records"),
            "usage_hours": usage.to_dict(orient="records"),
            "comparison": comparison.to_dict(orient="records"),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class ResetRequest(BaseModel):
    conversation_id: Optional[str] = None


@app.post("/api/conversation/reset")
def reset_conversation(req: ResetRequest = None):
    conv_id = f"{current_user_label()}:{(req.conversation_id if req else None) or 'default'}"
    conversations.pop(conv_id, None)
    tool_calls_logs.pop(current_user_label(), None)
    return {"status": "reset", "conversation_id": conv_id}


# --- Serve Frontend UI ---
FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"

if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")

    @app.get("/{full_path:path}")
    def serve_frontend(full_path: str):
        # SECURITY: resolve and confine to the dist directory — an encoded
        # ../ could otherwise escape and serve arbitrary files (e.g. .env)
        file_path = (FRONTEND_DIST / full_path).resolve()
        dist_root = FRONTEND_DIST.resolve()
        if (full_path and str(file_path).startswith(str(dist_root))
                and file_path.exists() and file_path.is_file()):
            return FileResponse(str(file_path))
        return FileResponse(str(FRONTEND_DIST / "index.html"))
