# Code review against `ASSIGNMENT.md`

Review date: 2026-12-23

I reviewed all five packages, their tests and READMEs, the root `mise.toml`/`CLAUDE.md`, the three update write-ups, and checked the implementation against `ASSIGNMENT.md`. I did not modify any existing source or test file; this file is the only change in the pull request.

## Verification run

- `mise run build` — passed. E1 32/32, J1 4/4, E6 73/73, P2 55/55, J2 36 passed with 21 expected strict xfails. The Python suites also passed with `-W error`.
- `mise run lint` — passed (both TypeScript typechecks and Python `compileall`).

Tests passing does not invalidate the findings below: most are in untested edge cases or trust boundaries.

## Findings

### High: P2 dry-run records every blocked tool call with the same span id

**Files:** `p2_tracing_replay/src/physarum_trace/dryrun.py:154-162`, `p2_tracing_replay/src/physarum_trace/db.py:5-15`

`dry_run_trace` creates one `ctx` with `start_trace()` and then passes that same context to `log.record` for the dry-run request span and for every blocked tool span. All of those rows therefore have the same `span_id` and `parent_span_id = None`. A probe of a dry run with one blocked call produced a request span and a tool-call span sharing `span_id = 23e94e638125f075`.

Consequences: span ids are not unique inside the trace; any real backend keyed by `(trace_id, span_id)` will reject or overwrite rows; trace viewers and replay tooling cannot reconstruct parent/child structure; multiple blocked calls are indistinguishable from one another. The SQLite schema has no uniqueness constraint, so the corruption is silent.

**Recommendation:** create a child span context for each blocked call (and set its parent to the dry-run root), or generate a fresh span id per record. Add a test asserting unique `span_id`s and one blocked span per blocked call.

### High: P2 accepts caller-supplied `traceparent` without binding the trace to the caller or tenant

**Files:** `p2_tracing_replay/src/physarum_trace/middleware.py:25-34`, `p2_tracing_replay/src/physarum_trace/request_log.py:77-96`

Any authenticated user can send an arbitrary `traceparent` header and the middleware joins that trace. `get_trace` decides ownership from the earliest entry request span's `user_id`, and inserts no user/tenant constraint on `trace_id`.

A caller who knows another user's trace id can attach their own request/tool spans to that trace (trace injection/poisoning). The owner then sees forged spans, and a dry run can be polluted with attacker-controlled spans. If an attacker can be the first writer for a chosen trace id, later spans for that id are attributed to the attacker's trace. The same trust exists for any service accepting `traceparent` from an untrusted edge.

**Recommendation:** treat `traceparent` from external clients as untrusted: either start a new trace at the authenticated edge and accept incoming `traceparent` only from trusted internal hops (or from a signed/allowlisted header), or persist and enforce a `(trace_id, user_id)` binding and reject writes that conflict. Add a test that a caller cannot append spans to another user's trace.

### Medium: P2 snapshot read has a TOCTOU ownership check

**File:** `p2_tracing_replay/src/physarum_trace/snapshots.py:43-56`

`_read` checks the session owner with one `SELECT`, then fetches the row with a second `SELECT` on the same autocommit connection (`isolation_level=None`). A concurrent first `write` for the same `session_id` can commit between the two statements. A reader that observed "no owner" can then return the row just written by another user; conversely, any future ownership rules relying on the first query are not enforced atomically. `write` correctly uses `BEGIN IMMEDIATE`, but `_read` does not take a read transaction or filter by `user_id`.

**Recommendation:** use one query that returns the row and its owner together and reject when the row's `user_id` differs, or wrap both selects in a transaction and check the fetched row's owner directly. Add a concurrent/insert-race test if possible.

### Medium: E6 agent MCP client follows redirects while forwarding the user's bearer token

**File:** `e6_mcp_invoice_tool/src/billing_mcp/agent_client.py:5-18`

`open_billing_session` imports the private `mcp.shared._httpx_utils.create_mcp_http_client` helper and passes the end user's `Authorization: Bearer ...` header. That helper sets `follow_redirects=True` (verified against the installed `mcp==1.26.0`/`httpx`). httpx strips `Authorization` only on some cross-origin redirects; same-origin redirects and HTTP-to-HTTPS cross-origin redirects can retain it. A misconfigured or compromised MCP URL can therefore receive the user's token after a redirect. The private import also makes upgrades brittle.

The server-side `BillingClient` deliberately sets `follow_redirects=False`; the agent client should not undo that protection.

**Recommendation:** construct an explicit `httpx.AsyncClient` with `follow_redirects=False` (or validate redirect targets/allowlist the origin before forwarding credentials), use a public MCP/httpx API, and add a redirect test that fails if the token is forwarded to a redirect target.

### Medium: E1 PR outcome updates overwrite `merged`/`closed` without a state condition

**File:** `e1_dependencies/src/handlers.ts:25-33`

`onPrOutcome` always writes `{ pr_state: outcome, pr_closed_at: now }`. Events can arrive out of order or be delivered more than once (the handler is documented as an event consumer). If `merged` is processed and a stale or duplicate `closed` event follows, `pr_state` becomes `closed`. A dependent waiting on `finish_condition: "merged"` then evaluates to `{ never: "pr_closed" }` and is permanently failed even though the predecessor PR was merged. The same loss of state can affect later-created dependents.

**Recommendation:** make PR state monotonic (never replace `merged` with `closed`), for example a conditional update that only sets `pr_state` when it is absent or not `merged`, and ignore stale outcomes. Add an out-of-order event test (`merged` then `closed`).

### Medium: E1 stranded sweep aborts the whole batch on one task error

**Files:** `e1_dependencies/src/sweep.ts:35-51`, `e1_dependencies/src/dependencies.ts:202-232`

Both loops call `evaluate`, `restartOrFail`, `settle`, and ultimately `orchestrator.invoke` without per-task error isolation. A transient `git.branchExists` failure, store error, conditional failure not converted, or orchestrator invoke error for one task throws out of `sweepStranded`, leaving all later WAITING/SUBMITTED tasks unprocessed. A retry may eventually pick them up, but a repeatedly failing task can starve every task after it. `now` is also captured only after the first loop, so a slow first loop can make freshly released tasks fall inside the grace calculation.

**Recommendation:** wrap each task's processing in try/catch, record the error, continue the batch, and aggregate failures in the sweep result; capture a single `now` at the start or per task consistently. Add a test where one task's `invoke` throws and another task in the same sweep still gets processed.

### Medium: E1 task creation is not atomic with evaluation/start, leaving stuck or duplicate tasks

**File:** `e1_dependencies/src/dependencies.ts:120-140`

`transactWrite` commits the task and reverse edges before `evaluate` (waiting case) and before `orchestrator.invoke` (root and release paths). If `evaluate` throws after commit, the client sees an error but the task exists; retrying the request creates a second task and duplicate edges. For a root task, if `orchestrator.invoke` throws, the row remains `SUBMITTED` with no `released_at`; `sweepStranded` explicitly leaves roots to ABCA's reconciler, so this standalone implementation has no recovery path. The same invoke gap exists in `release` at line 231.

**Recommendation:** add a request idempotency key and/or a compensatable status for failed starts; for standalone behavior, let the stranded sweep handle a bounded start failure for roots too, or mark a committed task for retry. At minimum document the failure mode and test it.

### Medium: P2 dry-run does not compare tool arguments or retrieval inputs

**Files:** `p2_tracing_replay/src/physarum_trace/dryrun.py:102,124-140`

LLM calls compare recorded messages (`line 117`), but `call_tool` only pops the next recorded span by tool name and never compares `rec["inputs"]["args"]` with the new `args`. A replayed agent that calls `delete_record(id=2)` where the recording called `delete_record(id=1)` gets no `tool_input_changed` divergence; if the tool is declared read-only and runs live, the new argument is executed (`allow_live_tools`). Retrieval results are copied into `req.retrievals` at line 102 but retrieval inputs/arguments are never compared either.

**Recommendation:** compare recorded tool arguments (and retrieval query/inputs) and append a divergence type; define behavior for mismatched counts and arguments. Add tests for changed tool args and changed retrieval query.

### Medium: P2 dry-run treats all spans in a multi-service trace as one agent's sequence

**File:** `p2_tracing_replay/src/physarum_trace/dryrun.py:70-80,90-109,144-148`

The README describes traces across services, but `dry_run_trace` selects `roots[0]` from the whole trace and then takes every `llm_call` and `tool_call` span in the trace. For a trace where a downstream service/agent also calls an LLM or tool, replaying the root agent will pop the downstream spans, report its own calls as `original_llm_call_not_made`/`original_tool_not_called`, or serve the downstream agent's recorded outputs to the root agent. There is no service/hop filter or span-parent scope.

**Recommendation:** scope replay to the root request's service/span subtree, or accept a target service/span parameter; record skipped spans explicitly rather than reporting them as missing calls. Add a multi-service trace test.

### Medium: P2 dry-run bypasses truncation handling for the recorded answer

**File:** `p2_tracing_replay/src/physarum_trace/dryrun.py:83-88,150`

`out(s, key)` warns when a recorded output is truncated and returns `None`. The final answer instead reads `(root["outputs"] or {}).get("answer")` directly. If the root answer was capped, the diff compares the new answer with the truncated JSON text and no warning is produced, contradicting the documented rule that truncated outputs cannot be served and should warn.

**Recommendation:** read the recorded answer through the same truncation-aware helper (or explicitly inspect `_truncated`) and append the warning before building the report. Test with a truncated root output.

### Medium: J2 secure tool records outcome `"ok"` and leaks exceptions when a non-`InvoiceError` fails

**File:** `j2_secure_tool_rewrite/secure_tool.py:69-83`

`get_invoice` initializes `outcome = "ok"` and only catches `InvoiceError`. The credential callback and client construction can raise arbitrary exceptions (for example, a token-exchange provider failure or configuration error). In that case the `finally` block records `{"outcome": "ok"}` in the audit record while the raw exception propagates out of the model-facing tool. That is both a false audit trail and a possible internal-error disclosure if the server exposes the exception text.

**Recommendation:** catch unexpected exceptions at the tool boundary, log only the exception class (as the E6 reference does), set a safe outcome such as `"error"`, and raise a fixed public exception. Add a test where `_credentials` raises.

### Medium: J2 secure tool lacks the response-size protections the E6 reference has

**File:** `j2_secure_tool_rewrite/secure_tool.py:84-113`

The secure rewrite validates the ID and host, disables redirects, checks ownership, and allowlists keys, but `client.get(...)` and `resp.json()` buffer the entire response in memory. `ASSIGNMENT.md` explicitly asks what happens when the billing call is slow, fails, or returns something huge. There is no content-length check or streamed byte cap, and allowlisted field values are not type-/length-checked, so a huge nested JSON value can still be returned. Compare `e6_mcp_invoice_tool/src/billing_mcp/invoices.py:141-150`, which caps the body and streams it.

**Recommendation:** stream the response with a byte cap, reject oversized/invalid content, validate the allowlisted fields, and add an oversized-response test.

### Low/medium: E6 JWT verification accepts tokens with no `token_use`

**File:** `e6_mcp_invoice_tool/src/billing_mcp/auth.py:57-67`

`claims.get("token_use", "access") != "access"` treats a missing `token_use` claim as an access token. A generic OIDC JWT with a matching `aud` but no `token_use` would pass (if issuer/key/audience match). This may be intentional to support non-Cognito issuers, but it weakens the "ID tokens rejected" guarantee and should be explicit.

**Recommendation:** require `token_use == "access"` unless a documented configuration flag opts into generic OIDC tokens; add a missing-`token_use` test.

### Low: E6 unexpected tool errors can propagate to the MCP boundary

**File:** `e6_mcp_invoice_tool/src/billing_mcp/server.py:58-67`

`get_invoice` converts only `InvoiceError` into `ToolError`. Any unexpected exception from the billing client or dependency can escape to the MCP server, where the default error mapping may expose an internal message. The reference server catches expected billing failures, but there is no final catch-all at the tool boundary.

**Recommendation:** catch unexpected exceptions after `InvoiceError`, log `type(e).__name__` without the token/response body, and raise a fixed `ToolError("Billing error.")`.

### Low/design: P2 does not record cost or latency despite the P2 prompt

**Files:** `p2_tracing_replay/src/physarum_trace/db.py:5-24`, `p2_tracing_replay/src/physarum_trace/request_log.py:45-67`

`ASSIGNMENT.md` asks what to record on each hop: identifiers, inputs, tool calls, versions, cost. The schema records identifiers, capped inputs/outputs, model/params, prompt version, tool name, side-effect and dry-run flags, but no token counts, cost, duration, or status code/error category beyond request outputs. The update-2 write-up also omits cost. For a "wrong answer at 3:10 pm" investigation, cost/token usage and per-hop latency are needed to distinguish prompt regression, gateway/model change, and retry behavior. (The prompt text is stored whole at `request_log.py:55-56`, bypassing the 8 KiB payload cap, so a large prompt also has no bound.)

**Recommendation:** add explicit token/cost/duration fields (or a structured `usage` payload) with caps, and a prompt-size cap while preserving the content hash. Document how cost is attributed from the LLM gateway.

### Low/design: P2 dry run is not a sandbox

**File:** `p2_tracing_replay/src/physarum_trace/dryrun.py:124-140`

Blocking applies only when the agent calls the injected `call_tool` callback with a declared side-effecting/undeclared tool. The supplied agent function is arbitrary Python and can perform direct filesystem, network, or subprocess side effects without touching `call_tool`; `allow_live_tools` also trusts the registry's `side_effect` flag. This is acknowledged in the design as a dry-run helper, but `ASSIGNMENT.md` asks how to replay safely; the boundary should be stated clearly and enforced for untrusted agents (for example, run in a restricted process/container, or make the API accept only declarative steps).

**Recommendation:** document the trust assumption prominently; for untrusted replay, isolate execution and pass only a restricted tool facade. Add a note that "read-only" registry entries are assumed trusted.

### Low/design: E1 `pr_open` and `checks_green` ignore `pr_state` after closure

**File:** `e1_dependencies/src/dependencies.ts:153-164`

For a `COMPLETED` predecessor with a `pr_url`, `pr_open` is satisfied unconditionally, and `checks_green` is satisfied when `build_passed === true`, even if `pr_state` is `closed` or `not_found`. The README defines these as event conditions ("COMPLETED with pr_url", "build passed"), so this appears intentional as "the PR was opened / checks were green at completion." It is still a semantic risk: a closed-unmerged PR with an existing branch releases dependents, and a manual `pr_state` update does not invalidate an already-released dependent. Clarify whether "finished" means the event happened or the PR is still valid, and add a test for a predecessor closed after release if that should block future dependents.

### Lower-priority notes

- `p2_tracing_replay/` has no `.python-version` file, although `CLAUDE.md` says each Python package pins 3.10. Only E6 and J2 contain it; this can cause local `uv` resolution to pick a different Python.
- `p2_tracing_replay/src/physarum_trace/request_log.py:107` uses `user_id = user_id or caller.user_id`, so an empty-string `user_id` silently searches the caller rather than being rejected; validate explicitly if empty values are invalid.
- `p2_tracing_replay/src/physarum_trace/middleware.py:32-34` only captures the token for an exact `"Bearer "` prefix and never resets the contextvars after `call_next`; if middleware is reused in a long-lived task/worker, stale values can leak. Use `ContextVar.reset()` in a `try/finally` and parse auth scheme case-insensitively or rely on the verified auth object.
- `update-3.md:24` calls the J1 suite "The three tests" while `j1_dependency_critique/test/critique.test.ts` defines four test cases (the third combines failed-predecessor and scan-scale checks). Align the prose or split the test if the assignment's "three tests" count is meant literally.
- Root `README.md` uses plain `npm install` and `uv sync` in the documented commands, while `CLAUDE.md` recommends `npm ci`/`uv sync --frozen` to verify committed lockfiles without updating them. The build script itself uses the frozen variants, so this is a documentation consistency issue.

## What looks solid

- E1's conditional release (`WAITING_DEPENDENCIES -> SUBMITTED` with a single winner), reverse-edge cascade, explicit `never` verdicts, branch-existing check for non-merged finishes, and acyclic check are well designed for the reference scope.
- E6's ID validation (`fullmatch`, ASCII), operator-configured billing base URL (the model cannot supply a host), no billing redirects, body cap and retry/deadline handling, server-side ownership check, and field allowlist are substantially stronger than the naive tool.
- P2's owner/debugger read scoping, missing-owner ambiguity, 401 for unauthenticated/service callers, memory `get_as_of`, and dry-run writes isolated under a new trace id are good foundations. The findings above are edge cases in those boundaries.
- J2's tests correctly distinguish the secure rewrite from the deliberately insecure version (36 passing, 21 strict xfails); the secure tool's fixed host, ID validation, credential lifetime, ownership check, and allowlist are the right core controls.
- The repo's build/lint entry points and package locks are consistent and all test counts match `CLAUDE.md`.
