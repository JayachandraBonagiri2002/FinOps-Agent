"""
Microsoft Entra ID authentication for the FinOps Agent.

Backend-driven authorization-code flow (MSAL Python, confidential client):
- Tokens never reach the browser — only an HttpOnly session cookie does.
- Each session stores its own MSAL token cache (SQLite via utils/store), so
  Azure SDK calls run AS THE LOGGED-IN USER and Azure RBAC enforces the
  user's real permissions. offline_access gives refresh tokens, so sessions
  outlive the 1-hour access token.

If ENTRA_CLIENT_ID is not configured, the app falls back to the legacy
single-user Azure CLI credential (nothing breaks for local dev).
"""
import json
import os
import threading
import time
import uuid

import msal
import requests
from azure.core.credentials import AccessToken
from dotenv import load_dotenv

from utils import store

load_dotenv()

TENANT_ID = os.getenv("ENTRA_TENANT_ID", "").strip()
CLIENT_ID = os.getenv("ENTRA_CLIENT_ID", "").strip()
CLIENT_SECRET = os.getenv("ENTRA_CLIENT_SECRET", "").strip()
REDIRECT_URI = os.getenv("ENTRA_REDIRECT_URI", "http://localhost:8000/api/auth/callback").strip()
FRONTEND_URL = os.getenv("FINOPS_FRONTEND_URL", "http://localhost:5173").strip()

AUTH_ENABLED = bool(TENANT_ID and CLIENT_ID and CLIENT_SECRET)
AUTHORITY = f"https://login.microsoftonline.com/{TENANT_ID}" if TENANT_ID else None

# Delegated scope for Azure Resource Manager — this is what lets the backend
# call Azure APIs as the user.
ARM_SCOPE = "https://management.azure.com/user_impersonation"
ARM_DEFAULT_SCOPE = "https://management.azure.com/.default"

SESSION_COOKIE = "finops_session"

# In-flight auth-code flows keyed by state (short-lived; a restart mid-login
# just means the user clicks Login again).
_pending_flows: dict = {}
_flows_lock = threading.Lock()

# Short in-memory access-token cache: (session_id, scopes) -> (token, expires_on).
# Avoids a DB round-trip + MSAL silent call on every SDK request.
_token_memo: dict = {}
_memo_lock = threading.Lock()


def _build_msal_app(token_cache: msal.SerializableTokenCache = None) -> msal.ConfidentialClientApplication:
    return msal.ConfidentialClientApplication(
        CLIENT_ID,
        client_credential=CLIENT_SECRET,
        authority=AUTHORITY,
        token_cache=token_cache,
    )


def initiate_login() -> str:
    """Start the auth-code flow. Returns the Microsoft login URL to redirect to."""
    app = _build_msal_app()
    flow = app.initiate_auth_code_flow(scopes=[ARM_SCOPE], redirect_uri=REDIRECT_URI)
    with _flows_lock:
        # Drop stale flows (older than 10 minutes)
        now = time.time()
        for state in [s for s, (_, ts) in _pending_flows.items() if now - ts > 600]:
            _pending_flows.pop(state, None)
        _pending_flows[flow["state"]] = (flow, now)
    return flow["auth_uri"]


def complete_login(query_params: dict) -> tuple:
    """Finish the auth-code flow. Returns (session_id, error_message)."""
    state = query_params.get("state", "")
    with _flows_lock:
        entry = _pending_flows.pop(state, None)
    if not entry:
        return None, "Login flow expired or unknown state — please try logging in again."
    flow = entry[0]

    cache = msal.SerializableTokenCache()
    app = _build_msal_app(cache)
    try:
        result = app.acquire_token_by_auth_code_flow(flow, query_params)
    except ValueError as e:
        return None, f"Login failed: {str(e)[:200]}"

    if "error" in result:
        return None, f"{result.get('error')}: {result.get('error_description', '')[:300]}"

    claims = result.get("id_token_claims", {})
    upn = claims.get("preferred_username", "")
    name = claims.get("name", "")
    oid = claims.get("oid", "")

    # Fetch the subscriptions THIS USER can see, with their own token
    subscriptions = _fetch_user_subscriptions(result["access_token"])

    session_id = f"sess-{uuid.uuid4().hex}"
    try:
        store.create_session(
            session_id, upn, name, oid,
            token_cache=cache.serialize(),
            subscriptions=json.dumps(subscriptions),
        )
    except OSError:
        # DPAPI encryption failed (fail-secure: we never store plaintext).
        # Surface a friendly login error instead of a raw 500.
        return None, "Could not securely store your session on this server. Contact the administrator (see dpapi_encrypt_failed in the logs)."
    return session_id, None


def _fetch_user_subscriptions(access_token: str) -> dict:
    """List subscriptions visible to the user's ARM token: {id: name}."""
    try:
        resp = requests.get(
            "https://management.azure.com/subscriptions?api-version=2020-01-01",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )
        if resp.status_code == 200:
            return {
                s["subscriptionId"]: s["displayName"]
                for s in resp.json().get("value", [])
                if s.get("state") == "Enabled"
            }
    except requests.RequestException:
        pass
    return {}


def refresh_session_subscriptions(session_id: str) -> dict:
    """Re-list the user's subscriptions with a fresh token."""
    token = acquire_token_for_session(session_id, [ARM_DEFAULT_SCOPE])
    if not token:
        return {}
    subs = _fetch_user_subscriptions(token["access_token"])
    if subs:
        store.update_session_subscriptions(session_id, json.dumps(subs))
    return subs


def acquire_token_for_session(session_id: str, scopes: list) -> dict | None:
    """Get an access token for the session's user (silent/refresh via MSAL)."""
    memo_key = (session_id, tuple(sorted(scopes)))
    now = time.time()
    with _memo_lock:
        memo = _token_memo.get(memo_key)
        if memo and memo[1] - now > 120:
            return {"access_token": memo[0], "expires_on": memo[1]}

    session = store.get_session(session_id)
    if not session or not session.get("token_cache"):
        return None

    # Token caches are DPAPI-encrypted at rest. Decrypt happens ONLY here
    # (the one place the cache is used), never in the per-request hot path.
    # None = corrupt/foreign ciphertext -> treat the session as expired.
    from utils import dpapi
    cache_blob = dpapi.unprotect(session["token_cache"])
    if not cache_blob:
        return None

    cache = msal.SerializableTokenCache()
    try:
        cache.deserialize(cache_blob)
    except (ValueError, json.JSONDecodeError):
        return None

    app = _build_msal_app(cache)
    accounts = app.get_accounts()
    if not accounts:
        return None

    result = app.acquire_token_silent(scopes, account=accounts[0])
    if not result or "access_token" not in result:
        return None

    if cache.has_state_changed:
        try:
            store.update_session_token_cache(session_id, cache.serialize())
        except OSError:
            # Encryption failed mid-refresh: skip persisting (fail-secure) —
            # the token below is still valid; next call re-acquires silently.
            pass

    expires_on = now + int(result.get("expires_in", 3600))
    with _memo_lock:
        _token_memo[memo_key] = (result["access_token"], expires_on)
    return {"access_token": result["access_token"], "expires_on": expires_on}


class EntraUserCredential:
    """azure-core TokenCredential that runs SDK calls as the logged-in user."""

    def __init__(self, session_id: str):
        self._session_id = session_id

    def get_token(self, *scopes, **kwargs):
        token = acquire_token_for_session(self._session_id, list(scopes) or [ARM_DEFAULT_SCOPE])
        if not token:
            from azure.core.exceptions import ClientAuthenticationError
            raise ClientAuthenticationError(
                "Your sign-in session expired. Please log in again."
            )
        return AccessToken(token["access_token"], int(token["expires_on"]))


def build_user_context(session_id: str) -> dict | None:
    """Build the per-request user context dict from a session cookie value."""
    session = store.get_session(session_id)
    if not session:
        return None
    try:
        subscriptions = json.loads(session.get("subscriptions") or "{}")
    except json.JSONDecodeError:
        subscriptions = {}
    return {
        "session_id": session_id,
        "upn": session.get("upn", ""),
        "name": session.get("display_name", ""),
        "oid": session.get("oid", ""),
        "credential": EntraUserCredential(session_id),
        "subscriptions": subscriptions,
        "selected_subscription": session.get("selected_subscription") or "all",
    }


def logout(session_id: str):
    with _memo_lock:
        for key in [k for k in _token_memo if k[0] == session_id]:
            _token_memo.pop(key, None)
    store.delete_session(session_id)
