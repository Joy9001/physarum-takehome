"""Read-only billing MCP server: streamable HTTP, stateless, bearer-auth on /mcp, open /health."""

import logging

import httpx
import uvicorn
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.fastmcp.server import Settings as FastMCPSettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse

from billing_mcp.auth import JwtVerifier, KeyResolver, VerifiedToken
from billing_mcp.config import Settings
from billing_mcp.invoices import BillingClient, InvoiceError, InvoiceOut, get_invoice_for_caller

logger = logging.getLogger(__name__)

# mcp 1.26.0's Settings.lifespan annotation references FastMCP before it is defined, and
# pydantic-settings >= 2.15 warns about the unresolved forward ref. Resolve it once FastMCP exists.
# Safe: FastMCP passes every Settings field explicitly. shortcut: drop when mcp fixes it upstream.
FastMCPSettings.model_rebuild()


class BillingMCPServer:
    def __init__(
        self,
        settings: Settings,
        key_resolver: KeyResolver | None = None,
        billing_transport: httpx.AsyncBaseTransport | None = None,
        billing_client: BillingClient | None = None,
    ):
        self.billing = billing_client or BillingClient(
            settings.billing_base_url, settings.billing_token, transport=billing_transport
        )
        self.mcp = FastMCP(
            "billing",
            token_verifier=JwtVerifier(settings, key_resolver),
            auth=AuthSettings(
                issuer_url=settings.issuer,
                resource_server_url=settings.resource_url or f"http://localhost:{settings.port}/mcp",
            ),
            host=settings.host,
            port=settings.port,
            stateless_http=True,
            json_response=True,
        )
        self._register_tools()

    def _register_tools(self):
        @self.mcp.custom_route("/health", methods=["GET"])  # custom routes bypass auth by design
        async def health(request: Request) -> JSONResponse:
            return JSONResponse({"status": "ok"})

        @self.mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False))
        async def get_invoice(invoice_id: str) -> InvoiceOut:
            """Fetch one of the caller's invoices by id (format INV-123456). Read-only."""
            token = get_access_token()
            if not isinstance(token, VerifiedToken) or not token.sub:
                raise ToolError("Authentication required.")  # fail closed
            try:
                return await get_invoice_for_caller(self.billing, token.sub, invoice_id)
            except InvoiceError as e:
                raise ToolError(e.public_message) from None


def create_app(settings: Settings | None = None, **kwargs):
    """ASGI app factory (uvicorn --factory). Reads env only when called."""
    return BillingMCPServer(settings or Settings.from_env(), **kwargs).mcp.streamable_http_app()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    s = Settings.from_env()
    uvicorn.run(create_app(s), host=s.host, port=s.port)


if __name__ == "__main__":
    main()
