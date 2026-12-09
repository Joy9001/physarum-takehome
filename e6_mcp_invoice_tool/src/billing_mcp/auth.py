"""JWT verification (Cognito-style) plugged into FastMCP's TokenVerifier protocol.

Audience policy: Cognito *access* tokens carry `client_id`, not `aud`. We accept a token if
  (a) it has an `aud` that contains the expected audience, or
  (b) it has NO `aud`, `token_use == "access"` and `client_id` is in the allowed list.
A token whose `aud` is present but wrong is rejected even if client_id is allowed.
Tokens with `token_use` other than "access" (e.g. "id") are rejected: they are not API credentials.
"""

import asyncio
import logging
from typing import Callable

import jwt
from mcp.server.auth.provider import AccessToken

from billing_mcp.config import Settings

logger = logging.getLogger(__name__)

LEEWAY_SECONDS = 30
KeyResolver = Callable[[str], object]  # token -> public key (blocking; run in a thread)


class VerifiedToken(AccessToken):
    """FastMCP's AccessToken has no subject field; carry the verified `sub` explicitly."""

    sub: str


def jwks_key_resolver(jwks_url: str) -> KeyResolver:
    client = jwt.PyJWKClient(jwks_url)  # caches keys; refetches on unknown kid
    return lambda token: client.get_signing_key_from_jwt(token).key


class JwtVerifier:
    def __init__(self, settings: Settings, key_resolver: KeyResolver | None = None):
        self._s = settings
        self._resolve = key_resolver or jwks_key_resolver(settings.jwks_url)

    def decode(self, token: str) -> dict:
        """Blocking. Raises jwt.PyJWTError on any failure."""
        if jwt.get_unverified_header(token).get("alg") != "RS256":
            raise jwt.InvalidAlgorithmError("only RS256 is accepted")
        key = self._resolve(token)
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=self._s.issuer,
            leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "sub"], "verify_aud": False},
        )
        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            raise jwt.InvalidTokenError("missing sub")
        if claims.get("token_use", "access") != "access":
            raise jwt.InvalidTokenError("token_use must be access")
        aud = claims.get("aud")
        if aud is not None:
            auds = [aud] if isinstance(aud, str) else aud
            if not self._s.audience or self._s.audience not in auds:
                raise jwt.InvalidAudienceError("audience mismatch")
        elif not (
            claims.get("token_use") == "access" and claims.get("client_id") in self._s.allowed_client_ids
        ):
            raise jwt.InvalidAudienceError("client_id not allowed")
        return claims

    async def verify_token(self, token: str) -> VerifiedToken | None:
        try:
            claims = await asyncio.to_thread(self.decode, token)
        except Exception as e:  # PyJWTError, JWKS fetch failures, malformed input: all mean "no"
            logger.warning("token rejected: %s", type(e).__name__)
            return None
        return VerifiedToken(
            token=token,
            client_id=str(claims.get("client_id") or claims.get("aud") or ""),
            scopes=str(claims.get("scope", "")).split(),
            expires_at=int(claims["exp"]) + LEEWAY_SECONDS,  # SDK re-checks expiry with no leeway
            sub=claims["sub"],
        )
