# Update 2: Three extensions, built and tested

Each extension is a standalone package in this folder, with its own tests. Paths are relative to each repo root, and `shared/` means `cdk/src/handlers/shared/`. ABCA is at `681770d5`, the agentic platform at `d94cc2fe`. Nothing in either repo was changed or deployed.

## E1. ABCA tasks that run in order (`e1_dependencies/`, TypeScript)

**Design:** any task can list `depends_on`. It is created as `WAITING_DEPENDENCIES` and starts when every predecessor is finished, from the predecessor's branch. I did not reuse the Linear/Jira sub-issue engine (`shared/orchestration-*.ts`). It defaults to the Linear channel and assumes Linear fields, and its API entry point `declarativeGraphSource` has no callers.

**Flow:** create writes the task and one reverse edge per predecessor in a single transaction. When a predecessor reaches a final status, the TaskTable stream looks up its dependents by key, with no table scan. A conditional `WAITING_DEPENDENCIES -> SUBMITTED` update lets exactly one caller win, and only the winner invokes the orchestrator.

**Where it plugs in**

| ABCA location | Change |
|---|---|
| `cdk/src/constructs/task-status.ts` | Add `WAITING_DEPENDENCIES` to `TaskStatus`, `PRE_ACTIVE_STATUSES`, `VALID_TRANSITIONS` (to `SUBMITTED`, `FAILED`, `CANCELLED`) |
| `shared/create-task-core.ts` `createTaskCore` | Validate `depends_on`; one `TransactWriteItems` for task and edges; skip the orchestrator call while waiting (as `PENDING_UPLOADS` does) |
| `shared/orchestrator.ts` `transitionTask`, payload at lines 844-853 | Reuse for release and fail. The payload already forwards `base_branch` and `merge_branches` (today from `channel_metadata`) |
| `shared/orchestration-base-branch.ts` `selectBaseBranch` | Reuse as is |
| TaskTable stream (`handlers/orchestration-reconciler.ts` uses one of two slots) | New consumer: re-check dependents of a finished task |
| `handlers/sweep-pr-outcomes.ts` | Feed `merged` / `closed` into `onPrOutcome` |
| New construct next to `handlers/reconcile-stranded-orchestrations.ts` | Scheduled stranded-task sweep |
| `handlers/confirm-uploads.ts:116`, `shared/cancel-task-core.ts:105`, `handlers/reconcile-concurrency.ts:31`, `handlers/reconcile-stranded-tasks.ts`, `web/src/core/components/StatusBadge.tsx:24` | Hard-coded status lists to update |

**Data and API changes**

- `CreateTaskRequest` (`shared/types.ts:872`): `depends_on?: string[]` (at most 10) and `finish_condition?`. Mirror both in `cli/src/types.ts` and `web/src/core/api/types.ts`, or `check-types-sync` fails.
- `TaskRecord` starts writing its existing, unused `depends_on` (`:441`), plus `finish_condition`, `base_branch`, `merge_branches`, `released_at` and `start_attempts`.
- New `DependencyEdgeTable` keyed by `predecessor_task_id` and `dependent_task_id`, holding `user_id`.

| `finish_condition` | Predecessor must be | Dependent starts from |
|---|---|---|
| `pr_open` | `COMPLETED` with a PR | predecessor branch |
| `checks_green` (default) | the same, and `build_passed === true` | predecessor branch |
| `merged` | PR merged | default branch |

With two or more predecessors, the dependent starts from the default branch and merges in each predecessor's branch, as `selectBaseBranch` already does.

- Failure reasons are written to `error_message`:
  - `dependency_failed:<id>`, plus a suffix when the cause is known: `:build_failed`, `:no_build_check_ran` (which says to use `pr_open`), `:pr_closed` or `:pr_not_found`.
  - `predecessor_branch_missing:<id>`: the predecessor never pushed its branch. There is no fallback to main.
  - `orchestrator_start_failed:<n>_attempts`.
- Create errors:
  - `dependency_not_found` is the same error for a missing task and another user's task.
  - The rest: `dependency_repo_mismatch`, `dependency_cycle`, `self_dependency`, `duplicate_dependency`, `too_many_dependencies`, `invalid_finish_condition`.

**Stranded-task sweep:** it re-checks every waiting task, so a lost event still releases a task or fails it with a cascade. It also restarts a released task that is still `SUBMITTED` after 5 minutes. A conditional claim on `released_at` stops overlapping sweeps from starting it twice. After 3 attempts the task fails, along with its dependents.

**Tests (32, plus a strict typecheck)**
- A chain of three tasks, each starting from its predecessor's branch.
- Every finish condition, including the no-build reason and `pr_open` as the escape hatch.
- Duplicate and concurrent stream deliveries start the dependent exactly once.
- An unpushed predecessor branch fails the dependent.
- Cycles (seeded into the store), self-dependency, duplicates and too many predecessors are rejected; another user's task gives the same error as a missing one; a different repo is rejected.
- Create races, cascades several levels deep, two-predecessor tasks, and an all-or-nothing create transaction.
- Five sweep scenarios.

**What can go wrong**

- `checks_green` is stricter than ABCA's `isSuccess` (`shared/orchestration-reconcile.ts:84` treats a missing `build_passed` as success). In repos with no build step, use `pr_open`. Otherwise every dependent fails, and the reason says why.
- `merged` waits on the hourly PR sweep. A PR the sweep does not follow never releases its dependent.
- The branch is checked before the claim, so a branch deleted between the check and the start is not caught.
- The sweep reads the whole status index on every run, so it needs paging at volume. Tasks with no dependencies that get stuck are left to ABCA's existing `reconcile-stranded-tasks.ts`.
- The in-memory store models conditional writes and transactions, but not throttling or DynamoDB limits.

## E6. Read-only `get_invoice` MCP tool (`e6_mcp_invoice_tool/`, Python)

**Design:** a new MCP server on `mcp==1.26.0`, the version the repo pins. It serves streamable HTTP without sessions. `/health` is open, and `/mcp` needs a bearer token. The caller's identity comes only from the verified token's `sub`, never from tool arguments.

**Where it plugs in** (agentic-platform)

| Location | Change |
|---|---|
| `src/agentic_platform/mcp_server/billing_mcp_server/` (new, next to `bedrock_kb_mcp_server/`) | This server |
| `k8s/helm/values/applications/billing-mcp-server-values.yaml` (new) | Uses the existing `mcp-server` chart, whose `/health` probe on port 8080 the stdio-only KB server cannot answer |
| `infrastructure/modules/irsa/` (new `billing_mcp.tf`, like `memory_gateway.tf`) | Pod role, if billing needs AWS access |
| `src/agentic_platform/core/middleware/auth/token_verifier.py` | Same fix platform-wide: it sets `verify_aud: False` and never checks the issuer |
| `service/memory_gateway/api/caller_identity.py` | Move into `core/` so every service shares the fail-closed scoping |
| `agent/jira_agent/jira_agent.py:37` | Agents must forward the user's token (`agent_client.open_billing_session`). Today the only MCP client runs the server as a local subprocess and passes no identity |

**Data and API**

- **The tool:** `get_invoice(invoice_id)`. It returns only `invoice_id`, `status`, `currency`, `total_amount_cents`, `issued_at`, `due_date` and `line_items`, and is marked `readOnlyHint`.
- **Errors:** invalid id, not found, or billing unavailable. None of them say whether an invoice exists.
- **Billing call (assumed: no billing API exists in either repo):** `GET {BILLING_API_BASE_URL}/invoices/{id}` with a service token and an `X-Caller-User-Id` header. The response must include `customer_user_id`.
- **Configuration:**
  - Env vars: `BILLING_MCP_ISSUER`, `BILLING_MCP_AUDIENCE` and/or `BILLING_MCP_ALLOWED_CLIENT_IDS`, `BILLING_API_BASE_URL`, `BILLING_API_TOKEN`.
  - Optional: `BILLING_MCP_JWKS_URL`.
  - The server refuses to start if a required variable is missing.
- **Token checks:**
  - RS256 only, with the exact issuer.
  - Either `aud` matches, or `token_use=access` with an allowed `client_id`. Cognito access tokens have no `aud`.
  - ID tokens are rejected. `exp`, `nbf` and `iat` are checked with 30 seconds of leeway.
  - There is no local bypass.
- **Ownership:** checked on the server. Another user's invoice gives byte-for-byte the same error as a missing one. Billing 403 and 404 both map to "not found".
- **`invoice_id`:** `INV-` followed by 6 to 12 ASCII digits, checked before any network call.
- **Billing client:**
  - Timeouts: 2 s to connect, 5 s to read, 10 s overall.
  - Retries: 3 attempts in total, only on connection errors, timeouts and 502/503/504.
  - Responses over 256 KiB are rejected, by header and while streaming.
  - Fields outside the allowed list are dropped.

**Tests (73, clean with `-W error`)**
- `/health` is open.
- 15 bad-token cases all get 401, and valid token shapes pass.
- Invalid ids make no HTTP call.
- Another user's invoice and a missing invoice give identical errors.
- Retry and no-retry cases, timeouts, the overall deadline, the size cap and malformed JSON.
- End to end: a real MCP client calls a uvicorn server with the forwarded token, and a bad token fails.

**What can go wrong**

- The billing contract is a guess and must be checked against the real API.
- The key fetcher (`PyJWKClient`) caches signing keys, but not misses: tokens with unknown key ids force a key fetch each time. There is no rate limiting or token revocation.
- Another user's invoice and a missing one return the same error content, but their timing is not equalised.
- The SDK's `Settings` forward-reference warning is fixed by `model_rebuild()` in `server.py`. Remove that once the SDK fixes it.

## P2. Tracing one request and re-running it safely (`p2_tracing_replay/`, Python)

**Debugging "a wrong answer yesterday at 3:10 pm":**
1. `yesterday_at(15, 10, tz)` turns that into a UTC time, handling daylight saving.
2. `find_requests(caller, around=...)` queries only the hour buckets it needs.
3. `get_trace` returns every hop.
4. `dry_run_trace` re-runs the request and reports the answer diff, the blocked calls and where the run diverged.

I named it "dry run" because ABCA already has a different `replay`: `GET /tasks/{id}/replay`, a read-only post-mortem.

**Where it plugs in**

| Location | Change |
|---|---|
| agentic-platform `core/middleware/configure_middleware.py`, `core/context/request_context.py` | Add the trace middleware inside `AuthMiddleware`, and the trace context variable next to the existing auth ones |
| `core/client/llm_gateway/litellm_gateway_client.py`, `core/client/memory_gateway/memory_gateway_client.py`, `core/client/retrieval_gateway/retrieval_gateway_client.py` | Add `trace_headers()` to their header builders. None send `traceparent` today |
| `k8s/helm/charts/litellm/templates/configmap.yaml`, `infrastructure/modules/ecs/litellmconfig.tf` | A LiteLLM callback that records prompts and responses (today `disable_spend_logs: true`, no callbacks) |
| `service/memory_gateway/client/memory/pg_memory_client.py` `upsert_session_context` | Replace the overwrite in place with a versioned insert |
| ABCA `shared/orchestrator.ts` `emitTaskEvent`, `agent/src/progress_writer.py`, `cdk/src/constructs/task-events-table.ts` | Add `trace_id` and an hour bucket to events, plus a bucket-keyed secondary index (today the table is keyed by task only) |
| ABCA `shared/strategies/agentcore-strategy.ts` | Carry `traceparent` in the `InvokeAgentRuntime` payload |

**Data and API**

- **Headers:** `traceparent` is read and sent onward, and `X-Request-ID` and `traceresponse` are set on responses.
- **Request log:** one row per step, holding:
  - trace, span and parent ids, service, user, kind and time;
  - the UTC hour bucket;
  - inputs and outputs, capped at 8 KiB with a truncation marker;
  - model and params, a prompt hash (the full prompt text is stored once per hash), tool name, side-effect flag, and a dry-run flag.
- **Lookup indexes:** (user, bucket, time) and (bucket, time).
- **Endpoints** call `annotate_request()` to record the user input, session and answer on their request.
- **Memory:** append-only snapshots keyed by session and version. Writes use an `expected_version` check, and `get_as_of(session, time)` reads the past.
- **Identity:** taken only from `request.state.auth`, and only a user (not a service) counts. Otherwise the request gets 401 and nothing is recorded. `X-User-Id` is ignored.
- **Reads:** scoped to the caller, and another user's trace looks the same as a missing one. The `trace-debugger` group can search, read and dry-run any user's traces, and the dry-run rows record `requested_by`.
- **Dry run:**
  - Tools with side effects, and undeclared tools, are never called: the agent gets a stub and the call is listed as blocked. A tool marked side-effecting in the original run stays blocked.
  - Read-only tools and the LLM return their recorded outputs, unless live calls are explicitly allowed.
  - Memory is read as it was when the request started. Results are written only under a new trace id marked as a dry run.

**Tests (55, clean with `-W error`)**
- `traceparent` parsing, and a three-service chain checked down to the headers each hop received.
- 401 for: no token, `X-User-Id` only, a forged token, and a service token.
- End to end: capture a request, find it once, dry-run it with the memory snapshot from that time.
- Hour and day boundaries, daylight-saving days in both directions, only the needed buckets queried, and the indexes actually used.
- Read scoping and the debugger role.
- Snapshot as-of reads, write conflicts and ownership.
- Dry-run blocking, divergences, live LLM params, the original trace left untouched, and the CLI.

**What can go wrong**

- Recording prompts and answers stores user data. It needs a retention limit, encryption, redaction, and auditing of the debugger role.
- The same model, params and seed can still give a different answer. The default dry run tests our code against recorded outputs; live mode shows what the model does today.
- Recorded read-only results can be stale, and truncated outputs cannot be served (the report warns).
- An endpoint that skips `annotate_request()` leaves the dry run nothing to rebuild.
- SQLite stands in for the real stores: DynamoDB with the bucket index (busy buckets need sharding) and a versioned Postgres table. The ABCA side is design only.
- The `trace-dry-run` CLI opens the database directly, so its identity flags scope results but do not authenticate.

## What I verified myself

- I ran all three suites: E1 32/32 plus `npm run typecheck`, E6 73/73, and P2 55/55.
- I read through the core logic: E1 `src/dependencies.ts` and `src/sweep.ts`, E6's tool, ownership and token checks, and P2's middleware and dry run.
- I chose and steered three changes after the first build:
  - keep `checks_green` strict, with an explicit `no_build_check_ran` reason and `pr_open` for repos without a build step;
  - take P2's identity only from the verified auth context, and scope reads to the caller or a debugger role;
  - add E1's stranded-task sweep.

## Verified through the coding-agent run

These checks were done by the coding agent during the session, not by hand:

- **Break-tests:** each key safeguard was removed on purpose and the tests then failed.
  - E1: the conditional release, and the sweep's restart claim.
  - E6: the ownership check.
  - P2: tool blocking, the owner check on reads, the 401, and the one-row-per-request filter.
- **A P2 gap, caught and fixed:** the dry run worked only on hand-made data, because the middleware recorded only method, path and status, and the lookup returned one row per hop. An end-to-end test now covers the path from capturing a request to dry-running it.
- **Paths and line references:** every path in the package READMEs exists, and the line references were spot-checked against the source.
- **The source facts this write-up relies on:**
  - `orchestrator.ts:844-853` forwards the base branch.
  - `isSuccess` treats a missing `build_passed` as a pass.
  - `verify_aud: False` in `token_verifier.py`, and the fake user when `ENVIRONMENT=local`.
  - `on_conflict_do_update` in `pg_memory_client.py`, and `disable_spend_logs: true` in LiteLLM.
  - No file in ABCA mentions `traceparent`.
- **Clean runs:** E6 and P2 also pass with `-W error`, and `git status` is clean in `abca/` and `agentic-platform/`.
