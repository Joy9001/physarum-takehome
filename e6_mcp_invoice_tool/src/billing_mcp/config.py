"""Environment configuration. Read lazily via Settings.from_env(); nothing is read at import time."""

import os
from dataclasses import dataclass


def _csv(value: str | None) -> tuple[str, ...]:
    return tuple(v.strip() for v in (value or "").split(",") if v.strip())


@dataclass(frozen=True)
class Settings:
    issuer: str  # exact `iss`, e.g. https://cognito-idp.<region>.amazonaws.com/<pool>
    jwks_url: str
    audience: str | None
    allowed_client_ids: tuple[str, ...]
    billing_base_url: str
    billing_token: str
    host: str = "0.0.0.0"
    port: int = 8080
    resource_url: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ

        def need(name: str) -> str:
            v = env.get(name, "").strip()
            if not v:
                raise RuntimeError(f"{name} must be set")
            return v

        issuer = need("BILLING_MCP_ISSUER").rstrip("/")
        audience = env.get("BILLING_MCP_AUDIENCE", "").strip() or None
        client_ids = _csv(env.get("BILLING_MCP_ALLOWED_CLIENT_IDS"))
        if not audience and not client_ids:
            raise RuntimeError("BILLING_MCP_AUDIENCE or BILLING_MCP_ALLOWED_CLIENT_IDS must be set")
        port = int(env.get("PORT", "8080"))
        return cls(
            issuer=issuer,
            jwks_url=env.get("BILLING_MCP_JWKS_URL") or f"{issuer}/.well-known/jwks.json",
            audience=audience,
            allowed_client_ids=client_ids,
            billing_base_url=need("BILLING_API_BASE_URL").rstrip("/"),
            billing_token=need("BILLING_API_TOKEN"),
            host=env.get("HOST", "0.0.0.0"),
            port=port,
            resource_url=env.get("BILLING_MCP_RESOURCE_URL") or None,
        )
