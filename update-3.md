# Update 3: Judging two AI answers

Each answer is backed by a small package in this folder, with tests that run against both the AI's version and the fix. Paths are relative to each repo root, and `shared/` means `cdk/src/handlers/shared/`. ABCA is at `681770d5`, the agentic platform at `d94cc2fe`. Nothing in either repo was changed.

## J1. "Add `depends_on` and a 1-minute cron that starts ready tasks" (`j1_dependency_critique/`, TypeScript)

**What is right:** keeping `depends_on` on the task is fine. ABCA's `TaskRecord` already has an unused `depends_on` field (`shared/types.ts:441`). A periodic sweep is also worth keeping, as a backup for lost events.

**What is risky**

- **Scale:** a 1-minute cron that scans every task reads the whole table on every run, even when nothing is waiting. The cost grows with every task ever created.
- **Double start:** two overlapping scans can both see B as ready, and both start it. Nothing makes the start conditional.
- **COMPLETED is not ready:** in ABCA, `COMPLETED` means the agent stopped. It does not mean the build passed, a PR was opened or merged, or even that the branch was pushed. `isSuccess` (`shared/orchestration-reconcile.ts:84`) already treats a missing `build_passed` as a pass.
- **Failed predecessors:** if A fails or is cancelled, B waits forever with no reason given.

**What I would change:** keep `depends_on` and a low-frequency recovery sweep as a backup. The main trigger becomes the TaskTable stream plus a reverse-edge table, so a finishing task finds its dependents by key. Add:
- a conditional status update, so B starts only once;
- an explicit `finish_condition` (`pr_open`, `checks_green`, `merged`);
- a check that A's branch exists, with no fallback to main;
- cascading failures, with the reason in `error_message`.

This is what `e1_dependencies/` does.

**The three tests** (in `j1_dependency_critique/test/critique.test.ts`). `src/naive.ts` reproduces the AI's design on purpose. Each check runs against the naive version and against E1. The test passes only if the check finds the bug in the naive version and E1 passes it, so a green run proves each test catches the bug.

| Test | Naive | E1 |
|---|---|---|
| 1. [Double start](j1_dependency_critique/test/critique.test.ts:177): two overlapping runs, plus the stream event delivered twice | B started twice | B started once |
| 2. [COMPLETED is not ready](j1_dependency_critique/test/critique.test.ts:178): A's build failed, A has no PR, or A's PR is still open under `merged` | B starts in all three cases, with no base branch | B fails with a reason, or keeps waiting for the merge. When A is ready, B starts from A's branch |
| 3. [Failed predecessor](j1_dependency_critique/test/critique.test.ts:179) and [scan cost](j1_dependency_critique/test/critique.test.ts:180): A failed, C depends on B; 1,000 unrelated tasks in the table | B and C stay pending forever; every run reads 1,002 rows | B and C fail with `dependency_failed:A` and `dependency_failed:B`; releasing B reads 3 rows |

**What can still go wrong:** E1's backup sweep reads every waiting task on each run, so its cost grows with the number of waiting tasks (not with the whole table).

## J2. The AI-written invoice tool (`j2_secure_tool_rewrite/`, Python)

**Problems in the AI's version**

| Problem | Severity | Why |
|---|---|---|
| The model builds the API URL | critical | Prompt injection can make the server call internal addresses, use `../` to reach other endpoints, or send the auth header to an outside server |
| A shared admin key in a `.env` in the repo | critical | It leaks through git history, gives a read-only tool full admin access, and you can't tell who called what or revoke one agent |
| The user's token saved in the task record | high | A live token ends up in the database, streams, backups and logs, where it can be reused. It can also expire mid-run |
| Request headers logged on errors | high | Auth tokens go straight into the logs |
| No ownership check | high | Any user can ask for someone else's invoice id |

**What to do instead**
- Take the base URL from server config.
- Check `invoice_id` strictly before any HTTP call.
- Use short-lived, scoped credentials from runtime secrets.
- Take the caller's identity from the verified request and check it against the invoice owner.
- Store only audit metadata in task records, never tokens. Log only the status code or error type on failure.

**The rewrite:** [`secure_tool.py`](j2_secure_tool_rewrite/secure_tool.py). The model can only pass an invoice id. Everything else comes from the server: the billing address, who the caller is, and a credential made for that caller on each call. Someone else's invoice gives the same "not found" as a missing one, and only a fixed list of fields comes back. `bad_tool.py` reproduces the AI's version on purpose.

**The tests** (`j2_secure_tool_rewrite/tests/test_tool.py`). Each one runs against the rewrite (must pass) and against the bad version (must fail).
- **Bad ids from the model:** path tricks such as `../admin`, `?customer=other`, `@evil.example`, a full URL, a trailing newline and full-width digits are rejected before any request is sent. A valid id goes only to the configured host and `/invoices/<id>`.
- **Another customer's invoice:** it looks exactly like a missing one. The tool has no customer-id parameter, and passing one is an error.
- **No tokens in task records:** after a successful call and after a failed one, the record contains no token and no auth header.
- **The `.env` admin key:** a `.env` with an admin key is placed in the working folder, and the key is never sent.
- **No auth in failure logs:** after an HTTP 500, a timeout and a connection error, neither the logs nor the error message contain the token or the auth header.

## What I verified myself

- I ran both new suites: J1 4/4 plus `npm run typecheck`, and J2 36 passed and 21 expected failures. With `--runxfail`, all 21 bad-version tests fail.
- I read through `secure_tool.py` and the J1 checks.

## Verified through the coding-agent run

These were done by the coding agent during the session, not by hand:

- **A bug caught in review:** in `secure_tool.py`, a billing response with malformed `line_items` (a string, or a list holding non-objects) raised a raw `TypeError` instead of the public error. It now raises `BillingUnavailable`, and `test_secure_malformed_line_items_is_public_error` covers it.
- **A test that passed for the wrong reason:** the first `.env` test passed on the bad version too, because httpx hides `Authorization` when headers are printed. The test now reads the header value directly.
- **Clean runs:** every suite in the repo passes: E1 32/32 plus typecheck, E6 73/73, P2 55/55, J1 4/4 plus typecheck, and J2 36 passed and 21 expected failures. E6, P2 and J2 also pass with `-W error`.

## Reflection

- In U3 I first planned to share memory and MCP servers too. `caller_identity.py` and the stdio-only MCP setup showed that only LiteLLM makes sense to share today.
- In P2, 50 passing unit tests still hid that the real 3:10 pm debug flow was broken and trusted `X-User-Id`. Next time I'd write the end-to-end test and the real auth check first.
- Building E1 surfaced ABCA's silent-pass traps (`isSuccess` accepting a missing `build_passed`, `repo.py` falling back to main), which I'd have flagged in U1.
