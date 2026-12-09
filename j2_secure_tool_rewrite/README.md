# J2: secure rewrite of an AI-written `get_invoice` tool

An AI tool wrote `get_invoice` so that it (1) builds the billing URL from a value the model passes in, (2) uses a shared admin key from a `.env` file in the repo, (3) stores the user's token in the task record, and (4) logs request headers when a call fails.

- `bad_tool.py`: a deliberate, minimal reproduction of that pattern. Do not copy it.
- `secure_tool.py`: the rewrite. The model supplies only `invoice_id`.
- `tests/`: each behaviour test runs on `secure` (must pass) and on `bad` as a strict `xfail` (must fail). A green run therefore shows that every test catches the bad version; if `bad` ever passes, the run goes red.

## Problems and fixes

| Problem in the bad pattern | Severity | Why | What the rewrite does | Test |
|---|---|---|---|---|
| Model-controlled URL / path (`f"{BILLING_URL}/{invoice_ref}"`) | critical | Path tricks, `?customer=`, `@host`, `//host` reach other endpoints or hosts, with the admin key attached (SSRF, key exfiltration, IDOR) | Input is only `invoice_id`, validated with `fullmatch` `INV-[0-9]{6,12}` (ASCII) before any request. Base URL comes from server config. Path is `/invoices/{quote(id, safe='')}`, redirects are not followed | `test_invalid_ids_rejected_with_zero_requests`, `test_valid_id_hits_configured_host_and_path`, `test_secure_does_not_follow_redirects` |
| Shared admin key read from a repo `.env` | critical | One key reaches every customer's data, and it is committed or copied with the repo. Any bug becomes a cross-customer leak | Credential provider `(caller) -> short-lived scoped token` (token exchange or scoped service credential). Nothing is read from `.env`. In production the provider gets secrets from a secret manager | `test_env_admin_key_never_sent`, `test_secure_uses_per_caller_credential` |
| No ownership check, whole upstream response returned | high | Any id the model guesses returns another customer's invoice, with internal fields | Caller comes from a server-verified `CallerContext`, never from tool args. Owner is checked after the fetch. A foreign invoice raises the same `InvoiceNotFound` as a 404. Output is an allowlist of fields | `test_foreign_invoice_looks_like_missing_invoice`, `test_response_is_allowlisted`, `test_secure_signature_has_no_identity_parameter`, `test_secure_rejects_extra_kwargs_before_any_request` |
| User token stored in the task record | high | The record is persisted, replayed and shown in traces. Anyone who reads it can act as the user | The tool never sees the user token. The per-call credential lives in a local variable. The record gets only an audit entry (invoice id, user id, outcome) | `test_task_record_holds_no_credentials`, `test_secure_audit_entry_has_ids_and_outcome_only` |
| Request headers logged on failure | high | `Authorization: Bearer ...` lands in log storage, readable by far more people than the secret store | Logs carry only the invoice id and the status code or exception class name. Errors have fixed public messages and use `from None` | `test_failures_leak_no_credentials` (500, timeout, connect error) |
| Raw upstream errors reach the model | medium | Status text, URLs and exception details leak internals and help the model probe | Non-200, timeout and connect errors map to `BillingUnavailable` with a fixed message | `test_secure_upstream_status_maps_to_fixed_public_error` |

## How access and data scope should be handled

Authenticate the user at the server and build the caller identity there; the model never supplies who it is acting for. Call downstream services with per-caller, short-lived, narrowly scoped credentials (token exchange or a scoped service credential), not one shared admin key. Enforce ownership server-side on every fetch, and return the same error for "not yours" and "does not exist". Keep secrets in a secret manager, not in the repo or in task records. Redact logs: record ids, status codes and exception class names, never headers or tokens.

## Run

```
cd j2_secure_tool_rewrite; uv sync; uv run pytest -q
```

If pytest fails on Windows with `PermissionError: [WinError 5]` on `...\pytest-of-<user>\pytest-current`, a stale link is left over in your temp folder. Delete it with `cmd /c rmdir "%LOCALAPPDATA%\Temp\pytest-of-<user>\pytest-current"`, or give pytest its own folder with `uv run pytest -q --basetemp .pytest-tmp`.

Expected result: all `secure` tests pass and all `bad` tests show as `xfailed`.
