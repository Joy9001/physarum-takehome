"""Agent-side helper: open an MCP session that forwards the *caller's* bearer token."""

from contextlib import asynccontextmanager

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client


@asynccontextmanager
async def open_billing_session(url: str, bearer_token: str):
    """Yield an initialized ClientSession; the token is the end user's, not a service token."""
    # Same client the deprecated streamablehttp_client built (MCP timeouts, redirects); we own its lifecycle.
    async with create_mcp_http_client(headers={"Authorization": f"Bearer {bearer_token}"}) as http:
        async with streamable_http_client(url, http_client=http) as (r, w, _):
            async with ClientSession(r, w) as session:
                await session.initialize()
                yield session
