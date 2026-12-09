import socket
import threading
import time

import httpx
import pytest
import uvicorn

from billing_mcp.agent_client import open_billing_session
from conftest import ALICE, make_token


@pytest.fixture
def live_url(server):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(server.mcp.streamable_http_app(), log_level="warning"))
    t = threading.Thread(target=srv.run, kwargs={"sockets": [sock]}, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    assert srv.started
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(timeout=5)


def payload(result) -> str:
    return result.model_dump_json()


async def test_e2e_get_invoice(live_url, billing):
    assert httpx.get(live_url + "/health").status_code == 200
    async with open_billing_session(live_url + "/mcp", make_token(sub=ALICE)) as s:
        tools = (await s.list_tools()).tools
        assert [t.name for t in tools] == ["get_invoice"]
        assert tools[0].annotations.readOnlyHint is True

        ok = await s.call_tool("get_invoice", {"invoice_id": "INV-000001"})
        assert not ok.isError
        assert ok.structuredContent["invoice_id"] == "INV-000001"
        assert "internal_notes" not in payload(ok) and "customer_user_id" not in payload(ok)

        other = await s.call_tool("get_invoice", {"invoice_id": "INV-000002"})  # Bob's
        missing = await s.call_tool("get_invoice", {"invoice_id": "INV-777777"})
        assert other.isError and missing.isError
        assert payload(other) == payload(missing)

        n = len(billing.calls)
        bad = await s.call_tool("get_invoice", {"invoice_id": "../etc/passwd"})
        assert bad.isError and len(billing.calls) == n  # zero calls for invalid id

        # identity comes only from the token: an extra user argument is ignored/rejected, never honoured
        smuggle = await s.call_tool("get_invoice", {"invoice_id": "INV-000002", "customer_user_id": "bob-sub"})
        assert smuggle.isError
    assert all(c.headers["x-caller-user-id"] == ALICE for c in billing.calls)


async def test_e2e_bad_token_fails(live_url):
    with pytest.raises(BaseException) as ei:
        async with open_billing_session(live_url + "/mcp", make_token(aud="nope")) as s:
            await s.call_tool("get_invoice", {"invoice_id": "INV-000001"})
    assert "401" in repr(ei.value) or "Unauthorized" in repr(ei.value) or "401" in str(ei.getrepr())
