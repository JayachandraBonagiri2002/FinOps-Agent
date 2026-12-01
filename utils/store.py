"""
Persistent store for approvals, executed actions, and audit log.
SQLite-backed so state survives backend restarts (uvicorn --reload wiped
the old in-memory lists on every file save).
"""
import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "finops.db")
BACKUP_DIR = os.path.join(os.path.dirname(DB_PATH), "backups")
BACKUP_KEEP = 14
_lock = threading.Lock()


def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    # WAL: report jobs add steady write traffic alongside request-path writes
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
    except sqlite3.Error:
        pass
    return conn


def init_db():
    with _lock, _conn() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS approvals (
                id TEXT PRIMARY KEY,
                tool TEXT NOT NULL,
                action TEXT NOT NULL,
                resource_name TEXT,
                resource_id TEXT,
                subscription TEXT,
                arguments TEXT,
                risk_level TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                requested_at TEXT,
                resolved_at TEXT,
                resolved_by TEXT,
                result TEXT
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS executed_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                resource TEXT,
                action TEXT,
                result TEXT,
                executed_at TEXT
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                event TEXT,
                detail TEXT
            )
        """)
        # Migrations (idempotent)
        for ddl in (
            "ALTER TABLE approvals ADD COLUMN requested_by TEXT",   # who asked
            "ALTER TABLE approvals ADD COLUMN reason TEXT",          # AI-stated why (shown to approver)
        ):
            try:
                c.execute(ddl)
            except sqlite3.OperationalError:
                pass  # column already exists
        c.execute("""
            CREATE TABLE IF NOT EXISTS report_runs (
                id TEXT PRIMARY KEY,
                month TEXT,
                environments TEXT,
                status TEXT NOT NULL DEFAULT 'queued',
                progress INTEGER DEFAULT 0,
                current_step TEXT,
                summary TEXT,
                artifacts TEXT,
                error TEXT,
                requested_by TEXT,
                created_at TEXT,
                started_at TEXT,
                finished_at TEXT
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS token_usage (
                upn TEXT PRIMARY KEY,
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS auth_sessions (
                id TEXT PRIMARY KEY,
                upn TEXT,
                display_name TEXT,
                oid TEXT,
                token_cache TEXT,
                subscriptions TEXT,
                selected_subscription TEXT DEFAULT 'all',
                created_at TEXT,
                last_seen TEXT
            )
        """)


def backup_db():
    """Daily backup of the audit/approvals database (call at app startup,
    NOT at import — tests and scripts must not touch the real DB).
    Consistent copy via the SQLite backup API; keeps the last BACKUP_KEEP days.
    Auth sessions (refresh-token caches) are WIPED from the backup copy —
    tokens must not be replicated into 14 extra unencrypted files."""
    try:
        if not os.path.exists(DB_PATH):
            return
        os.makedirs(BACKUP_DIR, exist_ok=True)
        today = datetime.now(timezone.utc).strftime("%Y%m%d")
        dest_path = os.path.join(BACKUP_DIR, f"finops_{today}.db")
        if os.path.exists(dest_path):
            return  # already backed up today
        with _lock:
            src = sqlite3.connect(DB_PATH, timeout=10)
            # Keep the WAL sidecar from growing without bound (token refreshes
            # write steadily); daily checkpoint at backup time is enough.
            try:
                src.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            dest = sqlite3.connect(dest_path)
            with dest:
                src.backup(dest)
            # Strip token material from the backup copy
            with dest:
                dest.execute("DELETE FROM auth_sessions")
            dest.execute("VACUUM")
            dest.close()
            src.close()
        # prune old backups
        backups = sorted(
            f for f in os.listdir(BACKUP_DIR)
            if f.startswith("finops_") and f.endswith(".db")
        )
        for old in backups[:-BACKUP_KEEP]:
            try:
                os.remove(os.path.join(BACKUP_DIR, old))
            except OSError:
                pass
    except (sqlite3.Error, OSError) as e:
        # A backup that fails silently for 14 days defeats its purpose — log it.
        try:
            from utils.applog import get_logger
            get_logger("store").error("backup_failed", extra={"evt": {"err": str(e)[:200]}})
        except Exception:
            pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _requester() -> str:
    """Identity of whoever caused this approval to be queued."""
    try:
        from utils.auth_context import current_user_label
        return current_user_label()
    except Exception:
        return "unknown"


def add_approval(tool: str, action: str, resource_name: str, arguments: dict,
                 resource_id: str = None, subscription: str = None,
                 risk_level: str = "medium", reason: str = None) -> str:
    """Queue an action for human approval. Returns the stable approval id.
    `reason` is the AI's one-line justification — labeled as such in the UI."""
    approval_id = f"apr-{uuid.uuid4().hex[:12]}"
    requested_by = _requester()
    with _lock, _conn() as c:
        c.execute(
            "INSERT INTO approvals (id, tool, action, resource_name, resource_id, subscription,"
            " arguments, risk_level, status, requested_at, requested_by, reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (approval_id, tool, action, resource_name, resource_id, subscription,
             json.dumps(arguments, default=str), risk_level, "pending", _now(), requested_by,
             (reason or "")[:300] or None),
        )
    audit("approval_queued", f"{action} on {resource_name} ({resource_id or 'unresolved id'}) by {requested_by} -> {approval_id}")
    return approval_id


def list_pending_approvals() -> list:
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT * FROM approvals WHERE status = 'pending' ORDER BY requested_at ASC"
        ).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        try:
            parsed = json.loads(d.get("arguments") or "{}")
            # Approvers must see every model-chosen argument (new_size, scope,
            # tags…). Tools that nest them use "parameters"; others (e.g.
            # assign_role's scope) keep them top-level — fall back to those.
            params = parsed.get("parameters")
            if not params:
                params = {k: v for k, v in parsed.items()
                          if k != "parameters" and not str(k).startswith("_") and v not in (None, "", {})}
            d["parameters"] = params or {}
        except (json.JSONDecodeError, TypeError):
            d["parameters"] = {}
        result.append(d)
    return result


def get_approval(approval_id: str):
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    return dict(row) if row else None


def resolve_approval(approval_id: str, status: str, resolved_by: str = "local-user", result: str = None) -> bool:
    """Mark an approval approved/rejected. Only transitions from 'pending' succeed."""
    with _lock, _conn() as c:
        cur = c.execute(
            "UPDATE approvals SET status = ?, resolved_at = ?, resolved_by = ?, result = ?"
            " WHERE id = ? AND status = 'pending'",
            (status, _now(), resolved_by, result, approval_id),
        )
        changed = cur.rowcount > 0
    if changed:
        audit(f"approval_{status}", f"{approval_id} by {resolved_by}")
    return changed


def set_approval_result(approval_id: str, result: str):
    """Attach the execution result to an already-resolved approval."""
    with _lock, _conn() as c:
        c.execute("UPDATE approvals SET result = ? WHERE id = ?", (result, approval_id))


def add_executed_action(resource: str, action: str, result: str):
    with _lock, _conn() as c:
        c.execute(
            "INSERT INTO executed_actions (resource, action, result, executed_at) VALUES (?,?,?,?)",
            (resource, action, result, _now()),
        )
    audit("action_executed", f"{action} on {resource}: {result[:200] if result else ''}")


def list_executed_actions(limit: int = 100) -> list:
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT * FROM executed_actions ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def count_pending() -> int:
    with _lock, _conn() as c:
        return c.execute("SELECT COUNT(*) FROM approvals WHERE status = 'pending'").fetchone()[0]


def count_executed() -> int:
    with _lock, _conn() as c:
        return c.execute("SELECT COUNT(*) FROM executed_actions").fetchone()[0]


# ---- Utilisation report runs ----

MAX_ACTIVE_REPORT_RUNS = 2


def create_report_run(run_id: str, month: str, environments: str, requested_by: str):
    """Register a run. Concurrency cap enforced ATOMICALLY inside the lock —
    1 active run per user, 2 global."""
    with _lock, _conn() as c:
        active = c.execute(
            "SELECT COUNT(*), SUM(CASE WHEN requested_by = ? THEN 1 ELSE 0 END)"
            " FROM report_runs WHERE status IN ('queued','running')",
            (requested_by,),
        ).fetchone()
        total_active, mine_active = active[0] or 0, active[1] or 0
        if mine_active >= 1:
            raise ValueError("You already have a report run in progress — wait for it to finish.")
        if total_active >= MAX_ACTIVE_REPORT_RUNS:
            raise ValueError("Maximum concurrent report runs reached — try again shortly.")
        c.execute(
            "INSERT INTO report_runs (id, month, environments, status, progress, requested_by, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (run_id, month, environments, "queued", 0, requested_by, _now()),
        )
    audit("report_run_created", f"{run_id} month={month} by {requested_by}")


def update_report_run(run_id: str, **fields):
    allowed = {"status", "progress", "current_step", "summary", "artifacts",
               "error", "started_at", "finished_at"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    for key in ("summary", "artifacts"):
        if key in updates and not isinstance(updates[key], (str, type(None))):
            updates[key] = json.dumps(updates[key], default=str)
    sets = ", ".join(f"{k} = ?" for k in updates)
    with _lock, _conn() as c:
        c.execute(f"UPDATE report_runs SET {sets} WHERE id = ?", (*updates.values(), run_id))


def get_report_run(run_id: str):
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM report_runs WHERE id = ?", (run_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    for key in ("summary", "artifacts"):
        try:
            d[key] = json.loads(d[key]) if d.get(key) else None
        except (json.JSONDecodeError, TypeError):
            pass
    return d


def list_report_runs(limit: int = 25):
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT id, month, environments, status, progress, current_step, requested_by,"
            " created_at, started_at, finished_at, error, summary"
            " FROM report_runs ORDER BY created_at DESC LIMIT ?", (limit,),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["summary"] = json.loads(d["summary"]) if d.get("summary") else None
        except (json.JSONDecodeError, TypeError):
            pass
        out.append(d)
    return out


def sweep_orphaned_report_runs():
    """Server restarts kill the job thread — mark interrupted runs failed."""
    with _lock, _conn() as c:
        c.execute(
            "UPDATE report_runs SET status='failed', error='interrupted by server restart',"
            " finished_at=? WHERE status IN ('queued','running')", (_now(),),
        )


# ---- Per-user LLM token usage (cumulative counters) ----
# One row per user, overall totals only — Jay explicitly wants "Jay — 100k
# tokens", not per-task breakdowns. created_at = first recorded usage (the
# UI shows "since <date>" so the number is interpretable). Kept in backups
# (not secret, unlike auth_sessions).

def add_token_usage(upn: str, prompt_tokens: int, completion_tokens: int):
    """Accumulate a turn's token usage onto the user's running total."""
    prompt_tokens = int(prompt_tokens or 0)
    completion_tokens = int(completion_tokens or 0)
    if not upn or (prompt_tokens <= 0 and completion_tokens <= 0):
        return
    now = _now()
    with _lock, _conn() as c:
        c.execute(
            "INSERT INTO token_usage (upn, prompt_tokens, completion_tokens, created_at, updated_at)"
            " VALUES (?,?,?,?,?)"
            " ON CONFLICT(upn) DO UPDATE SET"
            "   prompt_tokens = prompt_tokens + excluded.prompt_tokens,"
            "   completion_tokens = completion_tokens + excluded.completion_tokens,"
            "   updated_at = excluded.updated_at",
            (upn, prompt_tokens, completion_tokens, now, now),
        )


def list_token_usage() -> list:
    """All users' totals, biggest consumer first."""
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT upn, prompt_tokens, completion_tokens, created_at, updated_at"
            " FROM token_usage ORDER BY (prompt_tokens + completion_tokens) DESC"
        ).fetchall()
    return [dict(r) for r in rows]


# ---- Entra auth sessions ----
# token_cache holds MSAL refresh tokens — encrypted at rest via Windows DPAPI
# (utils/dpapi). protect() is fail-secure: if encryption errors on Windows the
# write raises rather than silently persisting plaintext. Reads are decrypted
# LAZILY by backend/auth.acquire_token_for_session (not here) so the
# per-request get_session hot path pays no crypto cost.

def create_session(session_id: str, upn: str, display_name: str, oid: str,
                   token_cache: str, subscriptions: str):
    from utils import dpapi
    with _lock, _conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO auth_sessions (id, upn, display_name, oid, token_cache,"
            " subscriptions, selected_subscription, created_at, last_seen) VALUES (?,?,?,?,?,?,?,?,?)",
            (session_id, upn, display_name, oid, dpapi.protect(token_cache), subscriptions, "all", _now(), _now()),
        )
    audit("login", f"{upn} ({oid})")


def get_session(session_id: str):
    if not session_id:
        return None
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM auth_sessions WHERE id = ?", (session_id,)).fetchone()
        if row:
            c.execute("UPDATE auth_sessions SET last_seen = ? WHERE id = ?", (_now(), session_id))
    return dict(row) if row else None


def update_session_token_cache(session_id: str, token_cache: str):
    from utils import dpapi
    with _lock, _conn() as c:
        c.execute("UPDATE auth_sessions SET token_cache = ? WHERE id = ?",
                  (dpapi.protect(token_cache), session_id))


def update_session_subscriptions(session_id: str, subscriptions: str):
    with _lock, _conn() as c:
        c.execute("UPDATE auth_sessions SET subscriptions = ? WHERE id = ?", (subscriptions, session_id))


def set_session_selected_subscription(session_id: str, selected: str):
    with _lock, _conn() as c:
        c.execute("UPDATE auth_sessions SET selected_subscription = ? WHERE id = ?", (selected, session_id))


def delete_session(session_id: str):
    with _lock, _conn() as c:
        row = c.execute("SELECT upn FROM auth_sessions WHERE id = ?", (session_id,)).fetchone()
        c.execute("DELETE FROM auth_sessions WHERE id = ?", (session_id,))
    if row:
        audit("logout", row["upn"] or "")


def audit(event: str, detail: str):
    try:
        with _lock, _conn() as c:
            c.execute("INSERT INTO audit_log (ts, event, detail) VALUES (?,?,?)", (_now(), event, detail))
    except sqlite3.Error:
        pass  # audit must never break the main flow


# init_db at import is cheap/idempotent DDL; backup_db is called from app
# startup (backend/api.py) so tests and scripts don't write backups.
init_db()
