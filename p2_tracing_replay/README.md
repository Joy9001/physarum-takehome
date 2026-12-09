# P2: trace one request across services, then dry-run it safely

Stand-alone sketch (stdlib + starlette + httpx + tzdata; sqlite3 stands in for the real stores).
Run: `uv sync && uv run pytest -q`.

Naming note: ABCA already has a read-only post-mortem endpoint called `replay`
(`get-task-replay.ts`, `bgagent replay`). This feature is deliberately called **dry run**
(`dry_run_trace`, CLI `trace-dry-run`) so the two are never confused.

## Debugging walkthrough: "wrong answer yesterday at 3:10 pm"

```python
from physarum_trace.timeutil import yesterday_at
from physarum_trace.request_log import RequestLog
from physarum_trace.snapshots import SnapshotStore
from physarum_trace.dryrun import dry_run_trace
from physarum_trace.context import get_caller

log, snaps = RequestLog("trace.db"), SnapshotStore("trace.db")

# 1. wall-clock in the user's tz -> UTC instant (DST-safe)
when = yesterday_at(15, 10, "America/New_York")

# 2. find the user's requests +/- 10 min. Only the needed hour buckets are queried.
caller = get_caller()  # verified identity from request.state.auth; raises AuthRequired if none
hits = log.find_requests(caller, around=when)          # caller's own requests (debugger: user_id="alice")

# 3. look at the whole trace across services (agent -> llm gateway -> memory gateway)
spans = log.get_trace(hits[0]["trace_id"], caller)      # llm_call / tool_call / retrieval / ... in order

# 4. dry-run it: recorded prompt, model+params, memory AS OF the trace start, recorded retrieval
report = dry_run_trace(log, snaps, hits[0]["trace_id"], caller, agent=my_agent, tools=my_tools)

# 5. diff
print(report.answer_diff, report.blocked_calls, report.divergences)
```

CLI equivalent of 4-5: `trace-dry-run --db trace.db --trace-id <id> --user-id alice [--debugger] --agent pkg.mod:agent --tools pkg.mod:TOOLS`
(an operator tool with direct DB access: its identity flags apply the same scoping but are not authentication).

## Identity and access

- `TraceContextMiddleware` takes the caller only from `request.state.auth`, the `AgenticPlatformAuth` that
  agentic-platform's `AuthMiddleware` sets after verifying the JWT (it must be the outer middleware). No verified
  `type == "user"` caller (missing, forged token, M2M service token) -> **401, nothing recorded**. Headers such as
  `X-User-Id` are ignored. `context.get_caller()` raises `AuthRequired` when there is no verified caller, like
  `caller_identity.get_caller_user_id`.
- Downstream hops get identity only from the forwarded bearer token, which they verify themselves.
- Reads are scoped: `find_requests` and `get_trace` take the `Caller`. Users see only their own requests and traces.
  Another user's trace returns `[]` exactly like a missing one, and a dry run of it raises the same `LookupError`.
  The `trace-debugger` role (a Cognito group, so it arrives in the verified `groups` claim) may search any user
  (`find_requests(caller, ..., user_id=...)`) and read or dry-run their traces. Dry-run rows are filed under the
  trace owner and record `requested_by`.
- The tests use a stub in place of JWT verification (`tests/helpers.py` `StubVerifiedAuth`, a fixed token -> auth
  map). E6 shows the real RS256/iss/aud verification.
(add `--live-llm pkg.mod:fn` to call a real model with the recorded params, `--allow-live-tool NAME` for a read-only tool).

## Design

| Piece | Module | Notes |
|---|---|---|
| W3C `traceparent` | `traceparent.py` | strict regex: version `00`, lowercase hex, non-zero ids. Invalid -> new trace, never raises. |
| Context + middleware | `context.py`, `middleware.py` | `trace_context_var` next to `auth_token_var`/`auth_context_var`. One span id minted per hop; sets `X-Request-ID` and `traceresponse`. |
| Outbound | `trace_headers()` | merge into the existing header dict (see `_get_auth_headers` in `tests/test_chain.py`). Our span id becomes the callee's parent. |
| Recording | `request_log.py` | one `spans` row per hop/step; `prompts` table keyed by sha256 of the system prompt text; payloads capped at 8 KiB with `{"_truncated": true, "original_chars": n, "preview": ...}`. |
| Time index | `db.py` | `bucket` = UTC `YYYY-MM-DDTHH`; indexes `(user_id, bucket, started_at)` and `(bucket, started_at)`: the DynamoDB GSI shape (bucket = partition key, started_at = sort key). `find_requests` runs one query per bucket in the window. |
| Memory | `snapshots.py` | append-only `(session_id, version)`; `expected_version` optimistic concurrency (`VersionConflict`); owner = whoever wrote version 1 (`PermissionError` otherwise, also for claiming someone else's id); `get_latest`, `get_as_of`. |
| Dry run | `dryrun.py`, `cli.py` | see below. |

Dry-run rules:
- Tools declare `side_effect`. Undeclared tools are treated as side-effecting (fail closed), and so is any tool the *original* run flagged `side_effect` even if today's registry says otherwise. Side-effecting tools are never invoked: the agent gets a stub and the call is listed in `blocked_calls`.
- Read-only tools return their recorded output (deterministic) unless named in `allow_live_tools`.
- LLM: serves recorded `llm_call` outputs in order; an injected `live_llm(messages, model, params)` is called with the recorded model and params.
- Divergences reported: `tool_not_in_original`, `extra_tool_call`, `original_tool_not_called`, `llm_input_changed`, `extra_llm_call`, `original_llm_call_not_made`.
- Only the trace owner can dry-run it. Writes go to a new trace id with `dry_run=1` (hidden from `get_trace`/`find_requests` by default), or nowhere (`record=False`). Snapshots are read-only here.

## Where this plugs into the real repos

| Concern | Path | Change |
|---|---|---|
| Register middleware, contextvars | `agentic-platform/src/agentic_platform/core/middleware/configure_middleware.py`, `core/context/request_context.py` | add the trace middleware next to `RequestContextMiddleware`, i.e. inside `AuthMiddleware` (it reads the verified caller from `request.state.auth`); add `trace_context_var` beside `auth_token_var`/`auth_context_var`. |
| Outbound headers | `core/client/llm_gateway/litellm_gateway_client.py` `_get_headers`, `core/client/memory_gateway/memory_gateway_client.py` `_get_auth_headers`, `core/client/retrieval_gateway/retrieval_gateway_client.py` | `return {**existing, **trace_headers()}`. None send `traceparent` today. |
| Keep prompts/responses at the LLM hop | `k8s/helm/charts/litellm/templates/configmap.yaml` (`disable_spend_logs: true`, no callbacks), `infrastructure/modules/ecs/litellmconfig.tf` (same flag) | add a LiteLLM custom callback that writes a `llm_call` span (trace id from the forwarded `traceparent`, model, params, prompt, response) instead of relying on spend logs alone. |
| Memory history | `service/memory_gateway/client/memory/pg_memory_client.py` `upsert_session_context` | replace `on_conflict_do_update` with an insert into a versioned table `(session_id, version, ...)`; `expected_version` via unique `(session_id, version)`; keep the owner `where user_id` check semantics. |
| ABCA events | `abca/cdk/src/handlers/shared/orchestrator.ts` `emitTaskEvent` (~:314), `abca/agent/src/progress_writer.py` `_put_event_best_effort` (~:521-546), `abca/cdk/src/constructs/task-events-table.ts` | stamp `trace_id`, `started_at`, `bucket` on events; add a GSI with `bucket` as partition key and `timestamp` as sort key (plus `user_id`+`bucket` for per-user lookup). The table is PK `task_id` / SK ULID with no GSI, so there is no cross-task time query today. |
| Carry trace into the agent runtime | `abca/cdk/src/handlers/shared/strategies/agentcore-strategy.ts` (`InvokeAgentRuntimeCommand`, payload `{ input: payload }`) | add `traceparent` to the payload so the agent's progress events join the same trace. |
| Observability | `core/observability/observability_facade.py` / `provider/otel_provider.py` | `setup_tracing()` is called but only `_setup_tracing` exists (broken), and `TelemetryMiddleware` is never registered. Fixing that is orthogonal; this module is stdlib-only and compatible with OTel (same header). |

## Limits (honest)

- **PII / retention.** Recorded prompts, tool args and answers are user data. Needs retention TTL (ABCA already computes one for events), access control (reads are owner- or debugger-scoped; the debugger role itself should be audited), redaction, and encryption at rest. Prompt text is stored whole (content-addressed), payloads are capped; a truncated recorded output cannot be served and is reported as a warning.
- **LLM nondeterminism.** Same model and params (even `seed`) do not guarantee same output; providers change model snapshots. The default dry run serves recorded outputs, so it exercises *your* code and tool wiring, not the model. `--live-llm` shows what the model does *now*.
- **Recorded tool results can be stale** for read-only tools; live calls are opt-in per tool name.
- **sqlite stand-in.** Real targets are DynamoDB (bucket GSI; very hot buckets need sharding, e.g. `bucket#n`) and Postgres (versioned table). Each operation opens its own connection; the concurrency test relies on sqlite's write lock, Postgres would use the unique `(session_id, version)` constraint.
- Wall times in a DST gap/overlap resolve with `fold=0`.
- The agent function contract `agent(req, llm, call_tool)` is ours; real agents need a thin adapter that routes their LLM and tool clients through those two callables.
