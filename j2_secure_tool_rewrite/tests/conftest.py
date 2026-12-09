"""Shared rig: one adapter per implementation. `impl_name` runs each test on secure, then on bad as a strict xfail."""

from dataclasses import dataclass
from typing import Callable

import httpx
import pytest

import bad_tool
import secure_tool

HOST = "billing.internal.example"
BASE = f"https://{HOST}"
USER_TOKEN = "user-token-SECRET-123"
ADMIN_KEY = "sk-admin-SHOULD-NOT-BE-USED"
CREDENTIAL = "scoped-u1-SECRET-456"  # what the secure rewrite's credential provider mints for u1
CALLER = secure_tool.CallerContext("u1", "t1")

INVOICES = {  # id -> owner
    "INV-123456": "u1",
    "INV-222222": "u2",
}


def billing(request: httpx.Request) -> httpx.Response:
    """Fake billing API: 200 with owner + extra fields, or 404."""
    inv = request.url.path.rsplit("/", 1)[-1]
    if inv not in INVOICES:
        return httpx.Response(404)
    return httpx.Response(200, json={
        "invoice_id": inv, "status": "paid", "currency": "USD", "total_amount_cents": 1000,
        "issued_at": "2026-01-01", "due_date": None,
        "line_items": [{"description": "x", "quantity": 1, "unit_amount_cents": 1000, "internal_cost": 7}],
        "customer_user_id": INVOICES[inv], "internal_note": "do not show",
    })


@dataclass
class Rig:
    call: Callable  # call(invoice_id) -> invoice dict, same shape for both implementations
    requests: list  # every request that reached the transport
    task_record: dict
    secrets: list  # values that must never be stored, logged or raised


@pytest.fixture(params=[
    "secure",
    pytest.param("bad", marks=pytest.mark.xfail(strict=True, reason="bad_tool is the deliberately insecure pattern; the test must bite")),
])
def impl_name(request):
    return request.param


@pytest.fixture
def make_rig(impl_name, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(f"ADMIN_API_KEY={ADMIN_KEY}\nBILLING_URL={BASE}/invoices\n")

    def build(handler=billing) -> Rig:
        requests, record = [], {}

        def recording(request):
            requests.append(request)
            return handler(request)

        transport = httpx.MockTransport(recording)
        if impl_name == "secure":
            tool = secure_tool.InvoiceTool(BASE, lambda caller: CREDENTIAL, CALLER, record, transport)
            return Rig(tool.get_invoice, requests, record, [USER_TOKEN, CREDENTIAL])
        call = lambda ref: bad_tool.get_invoice(ref, USER_TOKEN, record, transport=transport)  # noqa: E731
        return Rig(call, requests, record, [USER_TOKEN, ADMIN_KEY])

    return build
