"""Invoice domain: id validation, billing API client (GET only), response allowlist, ownership check."""

import asyncio
import logging
import re
import time
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

logger = logging.getLogger(__name__)

# ASCII only (re.ASCII makes [0-9] explicit anyway); fullmatch, so no trailing newline tricks.
INVOICE_ID_RE = re.compile(r"INV-[0-9]{6,12}", re.ASCII)
RETRY_STATUSES = {502, 503, 504}  # 500 is not retried: usually a deterministic bug, retrying only adds load
MAX_BODY_BYTES = 256 * 1024


class InvoiceError(Exception):
    """Base for errors safe to surface (message is the public text)."""

    public_message = "Billing error."


class InvalidInvoiceId(InvoiceError):
    public_message = "Invalid invoice_id: expected INV- followed by 6 to 12 digits."


class InvoiceNotFound(InvoiceError):
    public_message = "Invoice not found."


class BillingUnavailable(InvoiceError):
    public_message = "Billing service unavailable. Try again later."


class LineItem(BaseModel):
    description: str
    quantity: int
    unit_amount_cents: int


class InvoiceOut(BaseModel):
    """Allowlist of fields returned to the agent. Anything else billing sends is dropped."""

    model_config = ConfigDict(extra="ignore")
    invoice_id: str
    status: str
    currency: str
    total_amount_cents: int
    issued_at: str
    due_date: str | None = None
    line_items: list[LineItem] = []


class BillingInvoice(InvoiceOut):
    """What billing returns: the allowlist plus the owner (never forwarded)."""

    customer_user_id: str


def validate_invoice_id(invoice_id: object) -> str:
    if not isinstance(invoice_id, str) or not INVOICE_ID_RE.fullmatch(invoice_id):
        raise InvalidInvoiceId()
    return invoice_id


class BillingClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        connect_timeout: float = 2.0,
        read_timeout: float = 5.0,
        max_attempts: int = 3,
        total_deadline: float = 10.0,
        backoff_base: float = 0.2,
        max_body_bytes: int = MAX_BODY_BYTES,
    ):
        self._base = base_url.rstrip("/")
        self._token = token
        self._transport = transport
        self._timeout = (connect_timeout, read_timeout)
        self._max_attempts = max_attempts
        self._deadline = total_deadline
        self._backoff = backoff_base
        self._max_body = max_body_bytes
        self._client: httpx.AsyncClient | None = None  # lazy: created on first call inside the running loop
        self.attempts = 0  # last call's attempt count (for tests/diagnostics)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(transport=self._transport, follow_redirects=False)
        return self._client

    async def get_invoice(self, invoice_id: str, caller_user_id: str) -> BillingInvoice:
        validate_invoice_id(invoice_id)  # defence in depth: no network call for bad ids
        url = f"{self._base}/invoices/{quote(invoice_id, safe='')}"
        try:
            body = await asyncio.wait_for(self._fetch(url, caller_user_id), self._deadline)
        except asyncio.TimeoutError:
            raise BillingUnavailable() from None
        try:
            return BillingInvoice.model_validate_json(body)
        except ValidationError:
            logger.warning("billing response failed schema validation")
            raise BillingUnavailable() from None

    async def _fetch(self, url: str, caller_user_id: str) -> bytes:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "X-Caller-User-Id": caller_user_id,  # hint for billing-side scoping; we still check the owner
            "Accept": "application/json",
        }
        timeout = httpx.Timeout(connect=self._timeout[0], read=self._timeout[1], write=5.0, pool=2.0)
        self.attempts = 0
        for attempt in range(self._max_attempts):
            self.attempts += 1
            last = attempt == self._max_attempts - 1
            try:
                async with self._http().stream("GET", url, headers=headers, timeout=timeout) as resp:
                    if resp.status_code == 200:
                        return await self._read_capped(resp)
                    if resp.status_code in (403, 404):
                        raise InvoiceNotFound()  # indistinguishable on purpose
                    if resp.status_code not in RETRY_STATUSES:
                        logger.warning("billing returned %s", resp.status_code)
                        raise BillingUnavailable()
            except (httpx.ConnectError, httpx.TimeoutException):
                pass  # transient; fall through to retry
            except httpx.HTTPError:
                raise BillingUnavailable() from None
            if last:
                raise BillingUnavailable()
            await asyncio.sleep(self._backoff * 2**attempt)
        raise BillingUnavailable()  # unreachable with max_attempts >= 1

    async def _read_capped(self, resp: httpx.Response) -> bytes:
        declared = resp.headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > self._max_body):
            raise BillingUnavailable()
        buf = bytearray()
        async for chunk in resp.aiter_bytes():
            buf += chunk
            if len(buf) > self._max_body:
                raise BillingUnavailable()
        return bytes(buf)


async def get_invoice_for_caller(client: BillingClient, caller_user_id: str, invoice_id: str) -> InvoiceOut:
    """Ownership is enforced here, server-side. Foreign and missing invoices raise the same error."""
    validate_invoice_id(invoice_id)
    inv = await client.get_invoice(invoice_id, caller_user_id)
    if inv.invoice_id != invoice_id:
        raise BillingUnavailable()
    if inv.customer_user_id != caller_user_id:
        raise InvoiceNotFound()
    return InvoiceOut.model_validate(inv.model_dump(exclude={"customer_user_id"}))
