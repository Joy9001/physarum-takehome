"""Starlette middleware mirroring RequestContextMiddleware, plus trace context."""
from datetime import datetime, timezone

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from .context import auth_context_var, auth_token_var, caller_from_auth, request_io_var, trace_context_var
from .traceparent import continue_or_start, format_traceparent


class TraceContextMiddleware(BaseHTTPMiddleware):
    """Accept/mint trace context, mint a span per hop, expose it on the response.

    Must run INSIDE the auth middleware (add it to the app first: Starlette applies add_middleware
    LIFO). The caller comes only from `request.state.auth`, which agentic-platform's AuthMiddleware
    sets after verifying the JWT. No verified user -> 401 and nothing is recorded (fail closed).
    If `log` (a RequestLog) is given, one `request` span is recorded per hop.
    """

    def __init__(self, app, service: str = "service", log=None):
        super().__init__(app)
        self.service = service
        self.log = log

    async def dispatch(self, request, call_next):
        caller = caller_from_auth(getattr(request.state, "auth", None))
        if caller is None:
            return JSONResponse({"detail": "An authenticated user is required"}, status_code=401)
        ctx = continue_or_start(request.headers.get("traceparent"))
        trace_context_var.set(ctx)
        auth_context_var.set(caller)
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            auth_token_var.set(auth.split(" ", 1)[1])
        io = {"inputs": {}, "outputs": {}}
        request_io_var.set(io)
        started = datetime.now(timezone.utc)

        response = await call_next(request)

        response.headers["X-Request-ID"] = ctx.trace_id
        response.headers["traceresponse"] = format_traceparent(ctx.trace_id, ctx.span_id, ctx.flags)
        if self.log is not None:
            self.log.record(
                ctx, service=self.service, user_id=caller.user_id, kind="request", started_at=started,
                inputs={"method": request.method, "path": request.url.path, **io["inputs"]},
                outputs={"status": response.status_code, **io["outputs"]},
            )
        return response
