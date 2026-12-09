import asyncio

import httpx
import pytest

from billing_mcp.invoices import (
    BillingClient,
    BillingUnavailable,
    InvalidInvoiceId,
    InvoiceNotFound,
    get_invoice_for_caller,
    validate_invoice_id,
)
from conftest import ALICE, BOB, INVOICES

GOOD = INVOICES["INV-000001"]


def client(handler, **kw):
    kw.setdefault("backoff_base", 0.001)
    return BillingClient("http://b.internal", "tok", transport=httpx.MockTransport(handler), **kw)


@pytest.mark.parametrize("v", ["INV-000001", "INV-123456789012", "INV-999999"])
def test_valid_ids(v):
    assert validate_invoice_id(v) == v


@pytest.mark.parametrize(
    "v",
    [
        "", "INV-", "INV-12345", "INV-1234567890123", "inv-000001", "INV-00000a", " INV-000001",
        "INV-000001 ", "INV-000001\n", "INV-000001/", "../INV-000001", "INV-000001/../x",
        "INV-%2F00001", "INV-000001%2F..", "INV/000001", "INV-00000١", "INV-０００００１",  # arabic-indic, fullwidth
        "INV-000001\x00", "INV-000001?x=1", "INV-000001#", "A" * 5000, None, 123, ["INV-000001"],
    ],
)
async def test_invalid_ids_make_no_http_calls(v, billing):
    c = client(billing)
    with pytest.raises(InvalidInvoiceId):
        await get_invoice_for_caller(c, ALICE, v)
    with pytest.raises(InvalidInvoiceId):
        await c.get_invoice(v, ALICE)
    assert billing.calls == []


async def test_own_invoice_allowlisted_only(billing):
    out = await get_invoice_for_caller(client(billing), ALICE, "INV-000001")
    dumped = out.model_dump()
    assert set(dumped) == {
        "invoice_id", "status", "currency", "total_amount_cents", "issued_at", "due_date", "line_items"
    }
    assert set(dumped["line_items"][0]) == {"description", "quantity", "unit_amount_cents"}
    text = out.model_dump_json()
    assert "SECRET" not in text and "alice@example.com" not in text and "customer_user_id" not in text


async def test_request_shape(billing):
    await get_invoice_for_caller(client(billing), ALICE, "INV-000001")
    (req,) = billing.calls
    assert req.method == "GET" and str(req.url) == "http://b.internal/invoices/INV-000001"
    assert req.headers["authorization"] == "Bearer tok" and req.headers["x-caller-user-id"] == ALICE


async def test_foreign_and_missing_are_identical(billing):
    c = client(billing)
    errs = []
    for iid in ("INV-000002", "INV-777777"):  # Bob's; nonexistent
        with pytest.raises(InvoiceNotFound) as ei:
            await get_invoice_for_caller(c, ALICE, iid)
        errs.append((type(ei.value), ei.value.public_message, ei.value.args))
    assert errs[0] == errs[1]


async def test_billing_403_same_as_not_found():
    c = client(lambda r: httpx.Response(403))
    with pytest.raises(InvoiceNotFound):
        await c.get_invoice("INV-000002", ALICE)


async def test_billing_returning_wrong_invoice_is_unavailable():
    c = client(lambda r: httpx.Response(200, json={**GOOD, "invoice_id": "INV-000009"}))
    with pytest.raises(BillingUnavailable):
        await get_invoice_for_caller(c, ALICE, "INV-000001")


async def test_retry_503_then_success():
    n = {"i": 0}

    def h(r):
        n["i"] += 1
        return httpx.Response(503) if n["i"] < 3 else httpx.Response(200, json=GOOD)

    c = client(h)
    assert (await c.get_invoice("INV-000001", ALICE)).invoice_id == "INV-000001"
    assert c.attempts == 3


@pytest.mark.parametrize("status,exc", [(404, InvoiceNotFound), (403, InvoiceNotFound),
                                        (500, BillingUnavailable), (401, BillingUnavailable),
                                        (400, BillingUnavailable)])
async def test_no_retry_on_4xx_or_500(status, exc):
    calls = []
    c = client(lambda r: calls.append(1) or httpx.Response(status))
    with pytest.raises(exc):
        await c.get_invoice("INV-000001", ALICE)
    assert len(calls) == 1


async def test_503_exhausts_bounded_attempts():
    calls = []
    c = client(lambda r: calls.append(1) or httpx.Response(503), max_attempts=3)
    with pytest.raises(BillingUnavailable):
        await c.get_invoice("INV-000001", ALICE)
    assert len(calls) == 3


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("t"), httpx.ConnectTimeout("t"), httpx.ConnectError("c")])
async def test_timeout_and_connect_errors_bounded(exc):
    calls = []

    def h(r):
        calls.append(1)
        raise exc

    with pytest.raises(BillingUnavailable):
        await client(h, max_attempts=3).get_invoice("INV-000001", ALICE)
    assert len(calls) == 3


async def test_total_deadline_honored():
    async def slow(r):
        await asyncio.sleep(5)
        return httpx.Response(200, json=GOOD)

    c = client(slow, total_deadline=0.1)
    with pytest.raises(BillingUnavailable):
        await asyncio.wait_for(c.get_invoice("INV-000001", ALICE), 2)


async def test_oversized_with_content_length():
    c = client(lambda r: httpx.Response(200, content=b"x" * 2000), max_body_bytes=1000)
    with pytest.raises(BillingUnavailable):
        await c.get_invoice("INV-000001", ALICE)


async def test_oversized_without_content_length_aborts_stream():
    sent = {"n": 0}

    async def body():
        for _ in range(1000):
            sent["n"] += 1
            yield b"x" * 100

    c = client(lambda r: httpx.Response(200, content=body()), max_body_bytes=1000)
    with pytest.raises(BillingUnavailable):
        await c.get_invoice("INV-000001", ALICE)
    assert sent["n"] < 1000  # stopped early


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"invoice_id":"INV-000001"}',
                                  b'{"invoice_id":"INV-000001","customer_user_id":"a","status":"x","currency":"USD",'
                                  b'"total_amount_cents":"abc","issued_at":"t"}'])
async def test_malformed_or_bad_schema_unavailable(body):
    c = client(lambda r: httpx.Response(200, content=body))
    with pytest.raises(BillingUnavailable):
        await c.get_invoice("INV-000001", ALICE)


def test_lazy_env(monkeypatch):
    from billing_mcp.config import Settings

    for k in ("BILLING_MCP_ISSUER", "BILLING_API_BASE_URL", "BILLING_API_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(RuntimeError):
        Settings.from_env()
