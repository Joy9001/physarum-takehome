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
├── README.md
├── CLAUDE.md                 repository instructions for coding agents
├── mise.toml                 root build/lint tasks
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

- [mise](https://mise.jdx.dev/) (optional; needed for the root `mise run build` and `mise run lint` tasks)
- Node.js 24 or later (runs TypeScript tests natively), and npm
- [uv](https://docs.astral.sh/uv/). It installs Python and the dependencies listed in each `uv.lock`; Python 3.10 is pinned per package in `.python-version` and downloaded if needed.

## Run the tests

From the repository root, run everything with mise:

```bash
mise run build   # install dependencies, typecheck TypeScript, and run all tests
mise run lint    # typecheck TypeScript and syntax-check Python
```

The same commands work in PowerShell. Without mise, run each package directly from the repository root.

**Linux / macOS (bash)**

```bash
(cd e1_dependencies && npm install && npm run typecheck && npm test)            # E1: 32 tests
(cd j1_dependency_critique && npm install && npm run typecheck && npm test)    # J1: 4 tests
(cd e6_mcp_invoice_tool && uv sync && uv run pytest -q)                        # E6: 73 tests
(cd p2_tracing_replay && uv sync && uv run pytest -q)                          # P2: 55 tests
(cd j2_secure_tool_rewrite && uv sync && uv run pytest -q)                     # J2: 36 pass, 21 xfailed
```

**Windows (PowerShell)**

```powershell
Push-Location e1_dependencies; npm install; npm run typecheck; npm test; Pop-Location            # E1: 32 tests
Push-Location j1_dependency_critique; npm install; npm run typecheck; npm test; Pop-Location    # J1: 4 tests
Push-Location e6_mcp_invoice_tool; uv sync; uv run pytest -q; Pop-Location                        # E6: 73 tests
Push-Location p2_tracing_replay; uv sync; uv run pytest -q; Pop-Location                          # P2: 55 tests
Push-Location j2_secure_tool_rewrite; uv sync; uv run pytest -q; Pop-Location                     # J2: 36 pass, 21 xfailed
```

In J2, the bad version is expected to fail every behaviour test (21 strict xfails).

Add `-W error` to any pytest command to fail on any warning; all three suites pass that way. In J2, add `--runxfail` to see the 21 bad-version failures themselves.

On Windows only, if pytest fails with `PermissionError: [WinError 5]` on `...\pytest-of-<user>\pytest-current`, a stale link is left over in your temp folder. Delete it with `cmd /c rmdir "%LOCALAPPDATA%\Temp\pytest-of-<user>\pytest-current"`, or give pytest its own folder with `uv run pytest -q --basetemp .pytest-tmp`.
