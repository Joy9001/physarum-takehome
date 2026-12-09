# physarum-takehome

Take-home answers for [ABCA](https://github.com/aws-samples/sample-autonomous-cloud-coding-agents) and the [agentic platform](https://github.com/aws-samples/sample-agentic-platform/tree/d94cc2fe58f530e47a1c51e032fa30f269690198) (pinned at `d94cc2fe`): three extensions and two critiques of AI-written answers, each a standalone package with its own tests.

| Update | What it covers | Packages |
|---|---|---|
| [update-1.md](update-1.md) | U1-U3: how a coding task and a chat message flow through each platform, and what to share | none (reading only) |
| [update-2.md](update-2.md) | E1, E6, P2: design and findings | `e1_dependencies/`, `e6_mcp_invoice_tool/`, `p2_tracing_replay/` |
| [update-3.md](update-3.md) | J1, J2: judging two AI answers, and a reflection | `j1_dependency_critique/`, `j2_secure_tool_rewrite/` |

## Layout

```
physarum-takehome/
├── update-1.md               write-up: understanding the two platforms
├── update-2.md               write-up: plug-in points, API changes, tests, risks
├── update-3.md               write-up: judging two AI answers, reflection
├── e1_dependencies/          E1: ABCA tasks with depends_on (TypeScript)
│   ├── src/                  task-status, store (DynamoDB model), dependencies, sweep, handlers
│   ├── test/                 node:test suites
│   └── support/harness.ts    test environment (kept out of test/ so it is not run as a test)
├── e6_mcp_invoice_tool/      E6: read-only get_invoice MCP server (Python)
│   ├── src/billing_mcp/      config, auth (JWT), invoices (billing client), server, agent_client
│   └── tests/
├── p2_tracing_replay/        P2: tracing, request log, versioned memory, dry run (Python)
│   ├── src/physarum_trace/   traceparent, context, middleware, request_log, snapshots, dryrun, cli
│   └── tests/
├── j1_dependency_critique/   J1: the AI's cron design reproduced, checked against E1 (TypeScript)
│   ├── src/naive.ts          deliberate reproduction of the AI's design
│   └── test/                 3 checks, each must catch naive and pass E1
└── j2_secure_tool_rewrite/   J2: the AI's invoice tool and a secure rewrite (Python)
    ├── bad_tool.py           deliberate reproduction of the AI's tool
    ├── secure_tool.py        the rewrite
    └── tests/                each test must pass on the rewrite and fail on bad_tool (strict xfail)
```

Each package has its own README with the design details and a "Where this plugs in" table.

## Requirements

- Node.js 24 or later (runs TypeScript tests natively), and npm
- [uv](https://docs.astral.sh/uv/). It installs Python and the dependencies listed in each `uv.lock`.

## Run the tests

E1 (32 tests, plus a strict typecheck):

```powershell
cd e1_dependencies; npm install; npm run typecheck; npm test
```

E6 (73 tests):

```powershell
cd e6_mcp_invoice_tool; uv sync; uv run pytest -q
```

P2 (55 tests):

```powershell
cd p2_tracing_replay; uv sync; uv run pytest -q
```

J1 (4 tests, plus a strict typecheck that also covers the E1 code it imports):

```powershell
cd j1_dependency_critique; npm install; npm run typecheck; npm test
```

J2 (36 pass, 21 xfailed: the bad version is expected to fail every behaviour test):

```powershell
cd j2_secure_tool_rewrite; uv sync; uv run pytest -q
```

Run each command from this folder. Add `-W error` to any pytest command to fail on any warning; all three suites pass that way. In J2, add `--runxfail` to see the 21 bad-version failures themselves.

If pytest fails on Windows with `PermissionError: [WinError 5]` on `...\pytest-of-<user>\pytest-current`, a stale link is left over in your temp folder. Delete it with `cmd /c rmdir "%LOCALAPPDATA%\Temp\pytest-of-<user>\pytest-current"`, or give pytest its own folder with `uv run pytest -q --basetemp .pytest-tmp`.
