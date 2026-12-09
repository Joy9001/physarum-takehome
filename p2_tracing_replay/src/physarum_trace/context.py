"""contextvars next to an auth-like context (mirrors core/context/request_context.py)."""
import contextvars
from dataclasses import dataclass
from typing import Optional

from .traceparent import TraceContext, format_traceparent


DEBUGGER_ROLE = "trace-debugger"  # Cognito group allowed to read/dry-run other users' traces


class AuthRequired(Exception):
    """No verified caller on this request. Fail closed (401), like caller_identity.get_caller_user_id."""


@dataclass(frozen=True)
class Caller:
    """The verified caller, built only from request.state.auth (never from a client header)."""

    user_id: str
    roles: frozenset = frozenset()

    @property
    def is_debugger(self) -> bool:
        return DEBUGGER_ROLE in self.roles


def caller_from_auth(auth) -> Optional[Caller]:
    """Map agentic-platform's AgenticPlatformAuth (core/models/auth_models.py) to a Caller.

    Only `type == "user"` with a non-empty user_id counts; service (M2M) auth and anything else is None.
    """
    user = getattr(auth, "user", None) if getattr(auth, "type", None) == "user" else None
    user_id = getattr(user, "user_id", None)
    if not isinstance(user_id, str) or not user_id.strip():
        return None
    return Caller(user_id, frozenset(getattr(user, "groups", None) or ()))


auth_token_var = contextvars.ContextVar("auth_token", default=None)
auth_context_var = contextvars.ContextVar("auth_context", default=None)
trace_context_var = contextvars.ContextVar("trace_context", default=None)
request_io_var = contextvars.ContextVar("request_io", default=None)  # set per request by the middleware


def annotate_request(inputs: Optional[dict] = None, outputs: Optional[dict] = None) -> None:
    """Add business fields (user_input, session_id, answer) to this hop's recorded `request` span."""
    io = request_io_var.get()
    if io is not None:  # mutate the dict the middleware owns: endpoint and middleware run in different tasks
        io["inputs"].update(inputs or {})
        io["outputs"].update(outputs or {})


def get_auth_token() -> Optional[str]:
    return auth_token_var.get()


def get_caller() -> Caller:
    """The verified caller for this request; raises AuthRequired if there is none."""
    caller = auth_context_var.get()
    if not isinstance(caller, Caller):
        raise AuthRequired("an authenticated user is required")
    return caller


def get_trace_context() -> Optional[TraceContext]:
    return trace_context_var.get()


def trace_headers() -> dict:
    """Outbound headers: our span becomes the callee's parent. Merge into existing header dicts."""
    ctx = get_trace_context()
    if ctx is None:
        return {}
    return {"traceparent": format_traceparent(ctx.trace_id, ctx.span_id, ctx.flags)}
