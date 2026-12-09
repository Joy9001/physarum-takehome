"""Secure get_invoice: fixed host, validated id, per-caller credential, server-side ownership, no secrets stored or logged."""

import logging
import os
import re
from dataclasses import dataclass
from typing import Callable
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

INVOICE_ID_RE = re.compile(r"INV-[0-9]{6,12}", re.ASCII)  # fullmatch: no trailing-newline tricks
INVOICE_FIELDS = ("invoice_id", "status", "currency", "total_amount_cents", "issued_at", "due_date")
LINE_FIELDS = ("description", "quantity", "unit_amount_cents")


class InvoiceError(Exception):
    """Errors safe to show the model: the message is fixed public text."""

    public_message = "Billing error."
    outcome = "error"

    def __init__(self):
        super().__init__(self.public_message)


class InvalidInvoiceId(InvoiceError):
    public_message = "Invalid invoice_id: expected INV- followed by 6 to 12 digits."
    outcome = "invalid"


class InvoiceNotFound(InvoiceError):
    public_message = "Invoice not found."
    outcome = "not_found"


class BillingUnavailable(InvoiceError):
    public_message = "Billing service unavailable. Try again later."


@dataclass(frozen=True)
class CallerContext:
    """Created by the server after authenticating the request. Never built from tool arguments."""

    user_id: str
    tenant_id: str


class InvoiceTool:
    """One instance per authenticated request. The model only ever sees get_invoice(invoice_id)."""

    def __init__(
        self,
        base_url: str | None,
        credentials: Callable[[CallerContext], str],  # token exchange / scoped service credential, short-lived
        caller: CallerContext,
        task_record: dict | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        # Server config (constructor arg or the server process's env), never model input or a repo .env.
        self._base = (base_url or os.environ["BILLING_BASE_URL"]).rstrip("/")
        self._credentials = credentials
        self._caller = caller
        self._record = task_record
        self._transport = transport

    def get_invoice(self, invoice_id: str) -> dict:
        outcome, safe_id = "ok", None
        try:
            if not isinstance(invoice_id, str) or not INVOICE_ID_RE.fullmatch(invoice_id):
                raise InvalidInvoiceId()
            safe_id = invoice_id
            return self._fetch(invoice_id)
        except InvoiceError as exc:
            outcome = exc.outcome
            raise
        finally:  # audit holds ids and outcome only, never credentials
            if self._record is not None:
                entry = {"invoice_id": safe_id, "user_id": self._caller.user_id, "outcome": outcome}
                self._record.setdefault("audit", []).append(entry)

    def _fetch(self, invoice_id: str) -> dict:
        url = f"{self._base}/invoices/{quote(invoice_id, safe='')}"
        token = self._credentials(self._caller)  # local only: not stored on self, in the record, or in logs
        try:
            with httpx.Client(transport=self._transport, follow_redirects=False, timeout=5.0) as client:
                resp = client.get(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        except httpx.HTTPError as exc:
            logger.warning("billing call failed: invoice_id=%s error=%s", invoice_id, type(exc).__name__)
            raise BillingUnavailable() from None
        if resp.status_code in (403, 404):
            raise InvoiceNotFound()  # same error as a foreign invoice, so existence does not leak
        if resp.status_code != 200:
            logger.warning("billing call failed: invoice_id=%s status=%s", invoice_id, resp.status_code)
            raise BillingUnavailable()
        try:
            data = resp.json()
            if not isinstance(data, dict) or data.get("invoice_id") != invoice_id:
                raise ValueError
        except ValueError:
            logger.warning("billing response invalid: invoice_id=%s", invoice_id)
            raise BillingUnavailable() from None
        if data.get("customer_user_id") != self._caller.user_id:  # ownership enforced here, fail closed
            raise InvoiceNotFound()
        out = {k: data[k] for k in INVOICE_FIELDS if k in data}
        items = data.get("line_items", [])
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            logger.warning("billing response invalid: invoice_id=%s", invoice_id)
            raise BillingUnavailable()
        out["line_items"] = [{k: i[k] for k in LINE_FIELDS if k in i} for i in items]
        return out
