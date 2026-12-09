"""agent -> llm gateway -> memory gateway as Starlette apps wired with httpx ASGI transports."""
import asyncio

import httpx
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from physarum_trace.context import get_auth_token, trace_headers
from physarum_trace.middleware import TraceContextMiddleware
from physarum_trace.request_log import RequestLog

from helpers import ALICE, StubVerifiedAuth

T, P = "0af7651916cd43dd8448eb211c80319c", "b7ad6b7169203331"
seen = {}


def _get_auth_headers():
    """Same shape as memory_gateway_client._get_auth_headers, with trace headers merged in."""
    token = get_auth_token()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return {**headers, **trace_headers()}  # identity travels only as the forwarded bearer token


def make_app(name, log, handler):
    async def endpoint(request):
        seen[name] = dict(request.headers)
        return JSONResponse(await handler())
    app = Starlette(routes=[Route("/go", endpoint, methods=["POST"])])
    app.add_middleware(TraceContextMiddleware, service=name, log=log)
    app.add_middleware(StubVerifiedAuth)  # added last = outermost: auth runs before tracing
    return app


def build(log, on_agent=None):
    memory = make_app("memory-gateway", log, _const({"memory": []}))
    memory_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=memory), base_url="http://memory")

    async def llm_handler():
        r = await memory_client.post("/go", headers=_get_auth_headers())
        return {"text": "hi", "memory": r.json()}

    llm = make_app("llm-gateway", log, llm_handler)
    llm_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=llm), base_url="http://llm")

    async def agent_handler():
        if on_agent:
            on_agent()
        return (await llm_client.post("/go", headers=_get_auth_headers())).json()

    return make_app("agent", log, agent_handler)


def _const(value):
    async def h():
        return value
    return h


def run(app, headers):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent") as c:
            return await c.post("/go", headers=headers)
    return asyncio.run(go())


def test_three_hop_chain_keeps_one_trace_with_parent_child_spans(log):
    resp = run(build(log), {"traceparent": f"00-{T}-{P}-01", "Authorization": "Bearer tok-alice"})
    assert resp.status_code == 200 and resp.json()["memory"] == {"memory": []}

    spans = {s["service"]: s for s in log.get_trace(T, ALICE)}
    assert set(spans) == {"agent", "llm-gateway", "memory-gateway"}
    agent, llm, mem = spans["agent"], spans["llm-gateway"], spans["memory-gateway"]
    assert agent["parent_span_id"] == P
    assert llm["parent_span_id"] == agent["span_id"]
    assert mem["parent_span_id"] == llm["span_id"]
    assert len({agent["span_id"], llm["span_id"], mem["span_id"]}) == 3
    # what each downstream actually received on the wire, plus the auth header still flowing
    assert seen["llm-gateway"]["traceparent"] == f"00-{T}-{agent['span_id']}-01"
    assert seen["memory-gateway"]["traceparent"] == f"00-{T}-{llm['span_id']}-01"
    assert seen["memory-gateway"]["authorization"] == "Bearer tok-alice"
    assert all(s["user_id"] == "alice" for s in spans.values())
    assert resp.headers["X-Request-ID"] == T
    assert resp.headers["traceresponse"] == f"00-{T}-{agent['span_id']}-01"


def test_missing_or_garbage_traceparent_starts_new_trace_and_still_chains(log):
    resp = run(build(log), {"traceparent": "garbage", "Authorization": "Bearer tok-alice"})
    assert resp.status_code == 200
    trace_id = resp.headers["X-Request-ID"]
    assert trace_id != T
    spans = log.get_trace(trace_id, ALICE)
    assert sorted(s["service"] for s in spans) == ["agent", "llm-gateway", "memory-gateway"]
    assert [s["parent_span_id"] for s in spans if s["service"] == "agent"] == [None]


def test_fails_closed_without_verified_user_and_ignores_x_user_id(log):
    for headers in ({}, {"X-User-Id": "alice"}, {"Authorization": "Bearer forged"},
                    {"Authorization": "Bearer tok-service"}):  # M2M token is not a user either
        resp = run(build(log), {"traceparent": f"00-{T}-{P}-01", **headers})
        assert resp.status_code == 401, headers
    assert log.get_trace(T, ALICE) == []  # nothing recorded
