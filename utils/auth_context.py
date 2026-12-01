"""
Per-request user context for Entra ID authentication.

The backend sets the logged-in user's context (credential + their accessible
subscriptions + selected subscription) in a ContextVar at the start of each
request. The Azure tool layer reads it so every SDK call runs AS THE USER —
Azure RBAC then enforces the user's real permissions natively.

ContextVars don't automatically propagate into ThreadPoolExecutor workers,
so use submit_ctx() instead of executor.submit() for any work that needs
the user's credential. A plain module global would leak one user's
credential into another user's concurrent request.
"""
import contextvars

# Holds: {"session_id", "upn", "name", "credential", "subscriptions": {id: name},
#         "selected_subscription": "all" | name/id}
_USER_CONTEXT = contextvars.ContextVar("finops_user_context", default=None)


def set_user_context(ctx: dict | None):
    _USER_CONTEXT.set(ctx)


def get_user_context() -> dict | None:
    return _USER_CONTEXT.get()


def current_user_label() -> str:
    ctx = _USER_CONTEXT.get()
    if ctx and ctx.get("upn"):
        return ctx["upn"]
    return "local-cli-user"


def submit_ctx(executor, fn, *args, **kwargs):
    """executor.submit() that carries the current context (incl. user credential)
    into the worker thread."""
    ctx = contextvars.copy_context()
    return executor.submit(ctx.run, fn, *args, **kwargs)
