"""
Request-level security primitives for the FastAPI backend.

Pure logic lives here (unit-testable without the app); backend/api.py wires
it into middleware. Single-node by design: the rate limiter is in-process
and resets on restart — acceptable for this one-VM deployment, revisit if
the backend ever scales horizontally.
"""
import itertools
import threading
import time
from collections import deque

# ---- Rate limiting -------------------------------------------------------

# (path_prefix, max_requests, window_seconds) — first prefix match wins.
# Limits are per HTTP request, NOT per Azure/tool call inside a turn.
# Chat is 30/min (one message every 2s — demo-pace safe, team-reviewed);
# scans are expensive autonomous pipelines; dashboard has its own bucket so
# a tab-refresh bug can't burn the whole default quota.
RATE_LIMITS = (
    ("/api/chat", 30, 60),
    ("/api/scan", 3, 300),
    ("/api/approvals/action", 15, 60),
    ("/api/dashboard", 60, 60),
)
DEFAULT_LIMIT = (120, 60)      # every other /api/* path
EXEMPT_PATHS = {"/api/health"}  # monitoring probes must never 429


class RateLimiter:
    """Sliding-window limiter. Keys are (bucket, identity); identity is the
    signed-in UPN, else the client socket IP (request.client.host — never
    X-Forwarded-For, which a client can spoof). `time_fn` is injectable so
    tests don't sleep."""

    def __init__(self, time_fn=time.time):
        self._events: dict = {}          # (bucket, identity) -> deque[timestamps]
        self._lock = threading.Lock()    # held only for O(window) deque ops
        self._time = time_fn

    def check(self, path: str, identity: str):
        """Returns (allowed: bool, retry_after_seconds: int)."""
        if not path.startswith("/api/") or path in EXEMPT_PATHS:
            return True, 0
        bucket, limit, window = "default", *DEFAULT_LIMIT
        for prefix, lim, win in RATE_LIMITS:
            if path.startswith(prefix):
                bucket, limit, window = prefix, lim, win
                break
        now = self._time()
        key = (bucket, identity)
        with self._lock:
            q = self._events.get(key)
            if q is None:
                q = self._events[key] = deque()
            while q and now - q[0] >= window:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(window - (now - q[0])) + 1)
                return False, retry_after
            q.append(now)
            # Housekeeping: drop idle identities so the dict can't grow
            # forever. islice short-circuits at 1000 — no full O(n) scan +
            # slice while holding the lock (performance-team review).
            if len(self._events) > 2000:
                stale = list(itertools.islice(
                    (k for k, v in self._events.items() if not v), 1000))
                for k in stale:
                    self._events.pop(k, None)
            # Adversarial flood (many IPs, each kept active): idle-pruning
            # removes nothing, so hard-cap by evicting the OLDEST-inserted
            # buckets. A still-active source just restarts its window —
            # bounded memory beats perfect accounting under attack
            # (security-team review).
            if len(self._events) > 4000:
                for k in list(itertools.islice(iter(self._events), len(self._events) - 2000)):
                    self._events.pop(k, None)
        return True, 0


# ---- CSRF (defense-in-depth on top of SameSite=Lax) -----------------------

# Cross-site HTML forms cannot set custom headers, and a cross-origin fetch
# carrying one triggers a CORS preflight our allowlist rejects — so requiring
# this header on cookie-authenticated writes blocks CSRF even where Lax has
# gaps. Scripted clients using X-API-Key (no cookie) are unaffected.
CSRF_HEADER = "x-requested-with"
CSRF_HEADER_VALUE = "finops-ui"
_UNSAFE_METHODS = {"POST", "PUT", "DELETE", "PATCH"}
# ONLY the browser-redirect GET endpoints are exempt. POST /api/auth/logout
# and /api/auth/subscription are state-changing and MUST carry the header
# (team security review: a forced subscription switch is an attack).
_CSRF_EXEMPT = {"/api/auth/login", "/api/auth/callback"}


def csrf_reject(method: str, path: str, has_session_cookie: bool, header_value: str) -> bool:
    """True = block the request (403). Enforced only for cookie-authenticated
    unsafe methods on /api/* — header auth (X-API-Key) is CSRF-immune."""
    if method.upper() not in _UNSAFE_METHODS:
        return False
    if not path.startswith("/api/") or path in _CSRF_EXEMPT:
        return False
    if not has_session_cookie:
        return False
    return (header_value or "").strip().lower() != CSRF_HEADER_VALUE


# ---- Admin allowlist (v1: env list; Entra app roles are the v2 upgrade) ----

def parse_admin_upns(raw: str) -> set:
    """FINOPS_ADMIN_UPNS: comma-separated UPNs, case-insensitive, whitespace
    tolerated. Exact match only — 'admin@x.com' must never match
    'notadmin@x.com' (no substring matching)."""
    return {u.strip().lower() for u in (raw or "").split(",") if u.strip()}


def is_admin_upn(upn: str, admin_upns: set) -> bool:
    return bool(upn) and upn.strip().lower() in admin_upns


# ---- Security headers ------------------------------------------------------

_BASE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}

# SPA pages: allow self + the Google Fonts pair the built index.html uses.
# 'unsafe-inline' styles only (React libs inject <style>); scripts stay 'self'.
_CSP = ("default-src 'self'; script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' data: https://fonts.gstatic.com; "
        "img-src 'self' data:; connect-src 'self'")

# FastAPI's bundled /docs & /redoc pull swagger/redoc assets from a CDN —
# a strict CSP breaks them, and they're localhost-only dev tooling.
_CSP_SKIP_PREFIXES = ("/docs", "/redoc", "/openapi.json")


def security_headers_for(path: str) -> dict:
    headers = dict(_BASE_HEADERS)
    if path.startswith("/api/"):
        # Cost/approval data must not land in shared browser/proxy caches
        headers["Cache-Control"] = "no-store"
    elif not any(path.startswith(p) for p in _CSP_SKIP_PREFIXES):
        headers["Content-Security-Policy"] = _CSP
    return headers
