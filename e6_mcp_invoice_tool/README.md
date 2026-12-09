# E6: read-only `get_invoice` MCP tool

Standalone service exposing one MCP tool, `get_invoice(invoice_id)`, over streamable HTTP (stateless, port 8080).
It calls an internal billing API and returns only invoices owned by the authenticated caller.

## Design

- `billing_mcp/server.py` - `BillingMCPServer` (same shape as `BedrockKnowledgeBaseMCPServer`: wraps `FastMCP`, tools in `_register_tools`). `create_app()` returns the ASGI app. Routes: `/health` (open, 200 JSON) and `/mcp` (Bearer required, 401 otherwise).
- `billing_mcp/auth.py` - `JwtVerifier` plugged into FastMCP's `token_verifier=`. RS256 only, JWKS via `PyJWKClient`, required `exp/iat/iss/sub`, exact `iss`, 30s leeway, `nbf` honoured. No local/dev bypass and no `ENVIRONMENT` switch.
- `billing_mcp/invoices.py` - id validation (`INV-[0-9]{6,12}`, `fullmatch`, ASCII), billing client, response allowlist, ownership check.
- `billing_mcp/agent_client.py` - agent-side helper that opens an MCP session forwarding the caller's bearer token.

**Audience choice.** Cognito access tokens have `client_id`, not `aud`. Accepted: (a) `aud` contains `BILLING_MCP_AUDIENCE`, or (b) no `aud`, `token_use == "access"` and `client_id` in `BILLING_MCP_ALLOWED_CLIENT_IDS`. A present-but-wrong `aud` is rejected even if `client_id` is allowed. `token_use == "id"` tokens are rejected.

**Identity.** The only identity is the verified `sub` (carried on `VerifiedToken`, read with `get_access_token()`). The tool has no user argument. `sub` is also sent to billing as `X-Caller-User-Id` (a hint), but the owner check (`customer_user_id == sub`) is done here. Foreign and nonexistent invoices raise the same `InvoiceNotFound`, so the MCP result is byte-identical; billing 403 is mapped the same way.

**Billing client.** GET only; connect 2s / read 5s; up to 3 attempts, exponential backoff, only on connect errors, timeouts and 502/503/504; 4xx never retried; 500 not retried (deterministic server fault, retrying adds load); 10s total deadline. Body is streamed and aborted past 256 KiB (also rejected on `Content-Length`). Response is parsed with pydantic; only allowlisted fields are returned. Errors are one of: `Invoice not found.`, `Billing service unavailable. Try again later.`, `Invalid invoice_id...`.

## Threat model (bullets)

- Forged/unsigned/alg-confused token (none, HS256, wrong key, tampered): rejected, 401.
- Token for another issuer/audience/client, or an ID token replayed as an API token: rejected.
- Caller reads another user's invoice (IDOR): owner checked server-side from the token.
- Invoice ID enumeration: foreign == missing, indistinguishable.
- Path traversal / SSRF-ish via `invoice_id`: strict regex before any I/O, plus path-segment quoting, redirects not followed.
- Data leakage from billing's internal fields: pydantic allowlist output.
- Resource exhaustion by billing or slow upstream: body cap, timeouts, bounded retries, total deadline.
- Write access: none; GET only, one read-only-annotated tool.

## Environment

| Var | Required | Notes |
|---|---|---|
| `BILLING_MCP_ISSUER` | yes | exact `iss`, e.g. `https://cognito-idp.<region>.amazonaws.com/<pool>` |
| `BILLING_MCP_AUDIENCE` | one of these two | expected `aud` |
| `BILLING_MCP_ALLOWED_CLIENT_IDS` | one of these two | comma separated Cognito app client ids |
| `BILLING_MCP_JWKS_URL` | no | default `<issuer>/.well-known/jwks.json` |
| `BILLING_API_BASE_URL` | yes | internal billing API |
| `BILLING_API_TOKEN` | yes | service credential (inject from a secret) |
| `HOST` / `PORT` | no | default `0.0.0.0` / `8080` |
| `BILLING_MCP_RESOURCE_URL` | no | public URL of the MCP endpoint, used in OAuth resource metadata |

Env is read in `Settings.from_env()` when the app is built, never at import.

## Run / test

```
uv sync
uv run pytest -q
PYTHONPATH=src uv run python -m billing_mcp.server   # needs the env vars above
```

## Where this plugs into agentic-platform

| Change | Path |
|---|---|
| New server package, replacing this standalone layout | `src/agentic_platform/mcp_server/billing_mcp_server/` (next to `bedrock_kb_mcp_server/`) |
| Deployment using the existing `mcp-server` chart (probes `/health` on 8080, which the stdio-only KB server never served) | `k8s/helm/values/applications/billing-mcp-server-values.yaml` (model on `bedrock-kb-mcp-server-values.yaml`) |
| IRSA role/trust for the pod, if billing access or secrets need AWS permissions | `infrastructure/modules/irsa/` (new `billing_mcp.tf`, as `memory_gateway.tf`) |
| Fix `verify_aud: False` and add issuer check in the shared verifier | `src/agentic_platform/core/middleware/auth/token_verifier.py` |
| Move `get_caller_user_id` to core so every service shares the fail-closed scoping | from `service/memory_gateway/api/caller_identity.py` to `core/` |
| Agent forwards the user's token to MCP (today only stdio, no identity) | `agent/jira_agent/jira_agent.py:37` -> use `agent_client.open_billing_session` pattern |

## Known limits

- JWKS: relies on `PyJWKClient` default cache; rotation is handled by refetch on unknown `kid`, but there is no negative cache, so a flood of random `kid`s can cause JWKS fetches (add rate limiting or a negative cache).
- No rate limiting, no per-caller quotas, no audit log of invoice reads.
- No token revocation check (Cognito access tokens are valid until `exp`).
- FastMCP rejects expired tokens itself without leeway; `expires_at` is set to `exp + leeway` so our leeway applies.
- Shared `httpx.AsyncClient` is never explicitly closed; process lifetime only.
- Invoice schema and billing endpoint (`GET /invoices/{id}`, `X-Caller-User-Id`) are assumptions, not a real billing contract.
- DNS-rebinding protection of the SDK is only auto-enabled for loopback hosts; behind a gateway rely on network policy.
