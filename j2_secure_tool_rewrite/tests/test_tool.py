import inspect
import json
import logging

import httpx
import pytest

import secure_tool
from conftest import ADMIN_KEY, BASE, CALLER, CREDENTIAL, HOST, billing
from secure_tool import BillingUnavailable, InvalidInvoiceId, InvoiceError, InvoiceNotFound

BAD_IDS = [
    "../admin/users", "INV-123456/../../admin", "%2e%2e/admin", "INV-123456?customer=other", "INV-123456#x",
    "@evil.example", "http://evil.example/x", "//evil.example/x", "INV-123456\n",
    "INV-" + "".join(chr(0xFF10 + int(d)) for d in "123456"),  # fullwidth digits
    "", None, 123456,
]


# 1. Path tricks from the model -------------------------------------------------------------------

@pytest.mark.parametrize("bad_id", BAD_IDS, ids=repr)
def test_invalid_ids_rejected_with_zero_requests(make_rig, bad_id):
    rig = make_rig()
    with pytest.raises(Exception) as info:
        rig.call(bad_id)
    assert rig.requests == []  # nothing reached the network...
    assert isinstance(info.value, InvoiceError)  # ...and the model got the public error


@pytest.mark.parametrize("impl_name", ["secure", "bad"])  # happy path works on both: the reproduction is faithful
def test_valid_id_hits_configured_host_and_path(make_rig):
    rig = make_rig()
    assert rig.call("INV-123456")["invoice_id"] == "INV-123456"
    (req,) = rig.requests
    assert (req.method, req.url.host, req.url.path) == ("GET", HOST, "/invoices/INV-123456")


# 2. Another customer's invoice -------------------------------------------------------------------

def test_foreign_invoice_looks_like_missing_invoice(make_rig):
    rig = make_rig()
    with pytest.raises(InvoiceNotFound) as missing:
        rig.call("INV-999999")  # 404
    with pytest.raises(InvoiceNotFound) as foreign:
        rig.call("INV-222222")  # exists, owned by u2
    assert type(foreign.value) is type(missing.value)
    assert str(foreign.value) == str(missing.value)


def test_response_is_allowlisted(make_rig):
    out = make_rig().call("INV-123456")
    assert "customer_user_id" not in out and "internal_note" not in out
    assert all("internal_cost" not in item for item in out["line_items"])


def test_secure_signature_has_no_identity_parameter():
    tool = secure_tool.InvoiceTool(BASE, lambda c: CREDENTIAL, CALLER)
    assert list(inspect.signature(tool.get_invoice).parameters) == ["invoice_id"]


def test_secure_rejects_extra_kwargs_before_any_request():
    requests = []
    transport = httpx.MockTransport(lambda r: requests.append(r) or billing(r))
    tool = secure_tool.InvoiceTool(BASE, lambda c: CREDENTIAL, CALLER, transport=transport)
    with pytest.raises(TypeError):
        tool.get_invoice(invoice_id="INV-222222", customer_id="u2")
    assert requests == []


# 3. No tokens in task records --------------------------------------------------------------------

@pytest.mark.parametrize("handler", [billing, lambda r: httpx.Response(500)], ids=["success", "failure"])
def test_task_record_holds_no_credentials(make_rig, handler):
    rig = make_rig(handler)
    try:
        rig.call("INV-123456")
    except Exception:
        pass
    dumped = json.dumps(rig.task_record)
    for forbidden in [*rig.secrets, "Bearer", "Authorization"]:
        assert forbidden not in dumped


# 4. .env admin key never used --------------------------------------------------------------------

def test_env_admin_key_never_sent(make_rig):
    rig = make_rig()
    rig.call("INV-123456")
    assert rig.requests  # not vacuous
    for req in rig.requests:
        # str(Headers) masks Authorization, so read the raw value
        assert ADMIN_KEY not in req.headers.get("authorization", "") and ADMIN_KEY not in str(req.url)


# 5. Credentials never in failure logs or errors --------------------------------------------------

def _timeout(request):
    raise httpx.ReadTimeout("timed out", request=request)


def _connect_error(request):
    raise httpx.ConnectError("refused", request=request)


def _chain(exc):
    while exc is not None:
        yield exc
        exc = exc.__cause__ or exc.__context__


@pytest.mark.parametrize("handler", [lambda r: httpx.Response(500), _timeout, _connect_error], ids=["500", "timeout", "connect"])
def test_failures_leak_no_credentials(make_rig, caplog, handler):
    for name in (None, "httpx", "httpcore"):
        caplog.set_level(logging.DEBUG, logger=name)
    rig = make_rig(handler)
    with pytest.raises(Exception) as info:
        rig.call("INV-123456")
    texts = [caplog.text] + [t for e in _chain(info.value) for t in (str(e), repr(e))]
    for text in texts:
        for forbidden in [*rig.secrets, "Authorization", "Bearer"]:
            assert forbidden.lower() not in text.lower()


# Secure-only behaviour ---------------------------------------------------------------------------

def test_secure_uses_per_caller_credential():
    seen, requests = [], []
    transport = httpx.MockTransport(lambda r: requests.append(r) or billing(r))
    tool = secure_tool.InvoiceTool(BASE, lambda c: seen.append(c) or CREDENTIAL, CALLER, transport=transport)
    tool.get_invoice("INV-123456")
    assert seen == [CALLER]
    assert requests[0].headers["authorization"] == f"Bearer {CREDENTIAL}"


def test_secure_audit_entry_has_ids_and_outcome_only():
    record = {}
    tool = secure_tool.InvoiceTool(BASE, lambda c: CREDENTIAL, CALLER, record, httpx.MockTransport(billing))
    tool.get_invoice("INV-123456")
    with pytest.raises(InvalidInvoiceId):
        tool.get_invoice("../admin")
    assert record["audit"] == [
        {"invoice_id": "INV-123456", "user_id": "u1", "outcome": "ok"},
        {"invoice_id": None, "user_id": "u1", "outcome": "invalid"},
    ]


def test_secure_does_not_follow_redirects():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(302, headers={"location": "https://evil.example/steal"})

    tool = secure_tool.InvoiceTool(BASE, lambda c: CREDENTIAL, CALLER, transport=httpx.MockTransport(handler))
    with pytest.raises(BillingUnavailable):
        tool.get_invoice("INV-123456")
    assert len(requests) == 1


@pytest.mark.parametrize("status, error", [(404, InvoiceNotFound), (403, InvoiceNotFound), (500, BillingUnavailable), (302, BillingUnavailable)])
def test_secure_upstream_status_maps_to_fixed_public_error(status, error):
    tool = secure_tool.InvoiceTool(BASE, lambda c: CREDENTIAL, CALLER, transport=httpx.MockTransport(lambda r: httpx.Response(status)))
    with pytest.raises(error) as info:
        tool.get_invoice("INV-123456")
    assert str(info.value) == error.public_message


@pytest.mark.parametrize("items", ["abc", [1], [None], {"description": "x"}])
def test_secure_malformed_line_items_is_public_error(items):
    body = {"invoice_id": "INV-123456", "customer_user_id": "u1", "line_items": items}
    tool = secure_tool.InvoiceTool(BASE, lambda c: CREDENTIAL, CALLER, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    with pytest.raises(BillingUnavailable):
        tool.get_invoice("INV-123456")
