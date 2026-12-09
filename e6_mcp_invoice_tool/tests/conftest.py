import asyncio
import base64
import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from billing_mcp.config import Settings
from billing_mcp.server import BillingMCPServer

ISS = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TEST"
AUD = "billing-mcp"
CLIENT_ID = "app-client-1"
ALICE, BOB = "alice-sub", "bob-sub"

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PRIV_PEM = _KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
)
PUB = _KEY.public_key()
_OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_token(*, sub=ALICE, alg="RS256", key=None, drop=(), **overrides) -> str:
    now = int(time.time())
    claims = {"sub": sub, "iss": ISS, "aud": AUD, "iat": now, "exp": now + 300}
    claims.update(overrides)
    for k in drop:
        claims.pop(k, None)
    if alg == "RS256":
        key = key or PRIV_PEM
    elif alg == "HS256":
        key = "a-shared-secret-that-is-long-enough-32b"
    else:
        key = None
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": "k1"})


def foreign_key_token(**kw) -> str:
    pem = _OTHER.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return make_token(key=pem, **kw)


def tamper(token: str) -> str:
    h, p, s = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
    claims["sub"] = BOB
    p2 = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"{h}.{p2}.{s}"


@pytest.fixture
def settings():
    return Settings(
        issuer=ISS,
        jwks_url=ISS + "/.well-known/jwks.json",
        audience=AUD,
        allowed_client_ids=(CLIENT_ID,),
        billing_base_url="http://billing.internal",
        billing_token="svc-secret",
    )


INVOICES = {
    "INV-000001": {
        "invoice_id": "INV-000001",
        "customer_user_id": ALICE,
        "status": "open",
        "currency": "USD",
        "total_amount_cents": 12345,
        "issued_at": "2026-01-02T00:00:00Z",
        "due_date": "2026-02-01",
        "line_items": [{"description": "Plan", "quantity": 1, "unit_amount_cents": 12345, "cost_center": "x"}],
        "internal_notes": "SECRET fraud flag",
        "customer_email": "alice@example.com",
    },
    "INV-000002": {  # Bob's
        "invoice_id": "INV-000002",
        "customer_user_id": BOB,
        "status": "paid",
        "currency": "USD",
        "total_amount_cents": 1,
        "issued_at": "2026-01-02T00:00:00Z",
    },
}


class FakeBilling:
    """MockTransport handler that records calls."""

    def __init__(self):
        self.calls: list[httpx.Request] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        inv = INVOICES.get(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(200, json=inv) if inv else httpx.Response(404, json={"detail": "nope"})


@pytest.fixture
def billing():
    return FakeBilling()


@pytest.fixture
def server(settings, billing):
    return BillingMCPServer(
        settings, key_resolver=lambda tok: PUB, billing_transport=httpx.MockTransport(billing)
    )


class ASGIClient:
    """Sync calls into the ASGI app via httpx.ASGITransport (starlette.testclient now wants httpx2).

    No lifespan: enough for /health and 401 checks, which never reach the session manager.
    App exceptions propagate, as with TestClient.
    """

    def __init__(self, app):
        self.app = app

    def request(self, method, url, **kw) -> httpx.Response:
        async def go():
            transport = httpx.ASGITransport(app=self.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
                return await c.request(method, url, **kw)

        return asyncio.run(go())

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)


@pytest.fixture
def http(server):
    return ASGIClient(server.mcp.streamable_http_app())
