"""DELIBERATELY INSECURE reproduction of the AI-written get_invoice tool. Do not copy; see secure_tool.py."""

import logging
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)


def _read_env(path: str = ".env") -> dict:
    env = {}
    for line in Path(path).read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip()
    return env


def get_invoice(invoice_ref, user_token, task_record, transport=None):
    env = _read_env()  # (2) shared admin key + URL from a .env in the repo / cwd
    url = f"{env['BILLING_URL']}/{invoice_ref}"  # (1) model-controlled path (or whole URL)
    headers = {"Authorization": f"Bearer {env['ADMIN_API_KEY']}"}
    task_record["user_token"] = user_token  # (3) user's token persisted in the task record
    try:
        with httpx.Client(transport=transport) as client:
            resp = client.get(url, headers=headers)
            resp.raise_for_status()
    except httpx.HTTPError:
        logger.error("billing call failed: headers=%s", headers)  # (4) credentials in logs
        raise
    return resp.json()  # no ownership check, no field allowlist
