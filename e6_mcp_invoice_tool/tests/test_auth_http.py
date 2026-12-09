import time

import pytest

from conftest import AUD, CLIENT_ID, ISS, foreign_key_token, make_token, tamper

INIT = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
HDRS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def post(http, token=None):
    h = dict(HDRS)
    if token is not None:
        h["Authorization"] = f"Bearer {token}"
    return http.post("/mcp", json=INIT, headers=h)


def test_health_is_open(http):
    r = http.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


now = lambda: int(time.time())  # noqa: E731
BAD = {
    "none": lambda: None,
    "garbage": lambda: "not-a-jwt",
    "expired": lambda: make_token(exp=now() - 3600, iat=now() - 7200),
    "wrong_iss": lambda: make_token(iss=ISS + "x"),
    "wrong_aud": lambda: make_token(aud="someone-else"),
    "wrong_client_id": lambda: make_token(drop=("aud",), token_use="access", client_id="evil"),
    "hs256": lambda: make_token(alg="HS256"),
    "alg_none": lambda: make_token(alg="none"),
    "tampered": lambda: tamper(make_token()),
    "wrong_signing_key": lambda: foreign_key_token(),
    "missing_sub": lambda: make_token(drop=("sub",)),
    "empty_sub": lambda: make_token(sub=""),
    "nbf_future": lambda: make_token(nbf=now() + 3600),
    "missing_exp": lambda: make_token(drop=("exp",)),
    "id_token": lambda: make_token(token_use="id"),
}


@pytest.mark.parametrize("name", BAD)
def test_mcp_rejects(http, name):
    r = post(http, BAD[name]())
    assert r.status_code == 401, name


def test_mcp_basic_auth_scheme_rejected(http):
    r = http.post("/mcp", json=INIT, headers={**HDRS, "Authorization": "Basic abc"})
    assert r.status_code == 401


@pytest.mark.parametrize(
    "kw",
    [
        {},  # aud matches
        {"aud": [AUD, "other"]},
        {"drop": ("aud",), "token_use": "access", "client_id": CLIENT_ID},  # Cognito access token
        {"exp": int(time.time()) - 10},  # inside 30s leeway
    ],
)
def test_valid_tokens_pass_auth(http, kw):
    # Auth passes; the session manager (no lifespan here) then fails, which is not a 401.
    with pytest.raises(RuntimeError):
        r = post(http, make_token(**kw))
        assert r.status_code != 401
        raise RuntimeError  # pragma: no cover
