# physarum-takehome

Standalone implementations of three extensions to [ABCA](https://github.com/aws-samples/sample-autonomous-cloud-coding-agents) and the [agentic platform](https://github.com/aws-samples/sample-agentic-platform/tree/d94cc2fe58f530e47a1c51e032fa30f269690198) (pinned at `d94cc2fe`), each with its own tests. Design and findings: [update-2.md](update-2.md).

## Layout

```
physarum-takehome/
├── update-2.md               write-up: plug-in points, API changes, tests, risks
├── e1_dependencies/          E1: ABCA tasks with depends_on (TypeScript)
│   ├── src/                  task-status, store (DynamoDB model), dependencies, sweep, handlers
│   ├── test/                 node:test suites
│   └── support/harness.ts    test environment (kept out of test/ so it is not run as a test)
├── e6_mcp_invoice_tool/      E6: read-only get_invoice MCP server (Python)
│   ├── src/billing_mcp/      config, auth (JWT), invoices (billing client), server, agent_client
│   └── tests/
└── p2_tracing_replay/        P2: tracing, request log, versioned memory, dry run (Python)
    ├── src/physarum_trace/   traceparent, context, middleware, request_log, snapshots, dryrun, cli
    └── tests/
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

Run each command from this folder. Add `-W error` to either pytest command to fail on any warning; both suites pass that way.

If pytest fails on Windows with `PermissionError: [WinError 5]` on `...\pytest-of-<user>\pytest-current`, a stale link is left over in your temp folder. Delete it with `cmd /c rmdir "%LOCALAPPDATA%\Temp\pytest-of-<user>\pytest-current"`, or give pytest its own folder with `uv run pytest -q --basetemp .pytest-tmp`.
