from datetime import datetime, timezone
from types import SimpleNamespace

from starlette.middleware.base import BaseHTTPMiddleware

from physarum_trace.context import DEBUGGER_ROLE, Caller
from physarum_trace.dryrun import ToolRegistry
from physarum_trace.traceparent import start_trace

SYSTEM_PROMPT = "You are a careful assistant."
ALICE, MALLORY = Caller("alice"), Caller("mallory")
DEBUGGER = Caller("dana", frozenset({DEBUGGER_ROLE}))

# Test double for agentic-platform's AuthMiddleware: it would verify the JWT (see E6); here a token
# maps straight to the AgenticPlatformAuth-shaped object it would put on request.state.auth.
TOKENS = {
    "tok-alice": SimpleNamespace(type="user", user=SimpleNamespace(user_id="alice", groups=[])),
    "tok-service": SimpleNamespace(type="service", user=None),
}


class StubVerifiedAuth(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if token in TOKENS:
            request.state.auth = TOKENS[token]
        return await call_next(request)
T0 = datetime(2025, 3, 4, 15, 10, tzinfo=timezone.utc)  # "yesterday 15:10"


def at(h, m, s=0):
    return datetime(2025, 3, 4, h, m, s, tzinfo=timezone.utc)


def seed_trace(log, snaps, user_id="alice", answer="Sent report. Ticket 7 is a login bug."):
    """Record what demo_agent.agent does, plus memory versions 15:00 / 15:05 / 16:00 (the 'current' one)."""
    snaps.write("s1", user_id, [{"role": "user", "content": "v1"}], SYSTEM_PROMPT, 0, at(15, 0))
    snaps.write("s1", user_id, [{"role": "user", "content": "v1"}, {"role": "assistant", "content": "v2-as-of-15:10"}],
                SYSTEM_PROMPT, 1, at(15, 5))
    snaps.write("s1", user_id, [{"role": "user", "content": "v3-CURRENT-after-incident"}], SYSTEM_PROMPT, 2, at(16, 0))
    memory = [{"role": "user", "content": "v1"}, {"role": "assistant", "content": "v2-as-of-15:10"}]
    user_input = "Email Bob the report and summarize ticket 7"
    base = [{"role": "system", "content": SYSTEM_PROMPT}] + memory + [{"role": "user", "content": user_input}]
    ctx = start_trace()
    params = {"temperature": 0.2, "max_tokens": 256, "seed": 7}
    kw = dict(service="agent", user_id=user_id)
    log.record(ctx, kind="request", started_at=T0, inputs={"user_input": user_input, "session_id": "s1"},
               outputs={"answer": answer}, **kw)
    log.record(ctx, kind="retrieval", started_at=at(15, 10, 1), inputs={"query": "ticket 7"},
               outputs={"results": ["Ticket 7: login bug"]}, **kw)
    log.record(ctx, kind="llm_call", started_at=at(15, 10, 2), inputs={"messages": base}, outputs={"text": "plan"},
               model="m-1", params=params, system_prompt=SYSTEM_PROMPT, **kw)
    log.record(ctx, kind="tool_call", started_at=at(15, 10, 3), tool_name="search_docs", side_effect=False,
               inputs={"args": {"query": "report"}}, outputs={"result": "Q1 report text"}, **kw)
    log.record(ctx, kind="tool_call", started_at=at(15, 10, 4), tool_name="send_email", side_effect=True,
               inputs={"args": {"to": "bob@example.com", "body": "Q1 report text"}}, outputs={"result": "sent"}, **kw)
    log.record(ctx, kind="llm_call", started_at=at(15, 10, 5),
               inputs={"messages": base + [{"role": "tool", "content": "Q1 report text"}]},
               outputs={"text": answer}, model="m-1", params=params, system_prompt=SYSTEM_PROMPT, **kw)
    return ctx.trace_id


class Spies:
    """Registry whose tool functions record calls."""

    def __init__(self, extra_side_effecting=()):
        self.calls = []
        self.registry = ToolRegistry()
        self.registry.register("search_docs", self._spy("search_docs"), side_effect=False)
        for name in ("send_email", "create_ticket", "git_push", *extra_side_effecting):
            self.registry.register(name, self._spy(name), side_effect=True)

    def _spy(self, name):
        def fn(**kw):
            self.calls.append((name, kw))
            return f"LIVE:{name}"
        return fn
