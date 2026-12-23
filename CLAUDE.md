# CLAUDE.md

Repository guidance for coding agents.

## What this repo is

Standalone reference implementations and critiques that support the physarum take-home for ABCA and the agentic platform. There is no root `package.json`, no root Python project, and no shared runtime package: each of the five packages is independent.

| Package | Language | Purpose |
|---|---|---|
| `e1_dependencies/` | TypeScript | E1: sequential ABCA tasks with `depends_on` (task status, in-memory DynamoDB model, dependency release/cascade, sweep, handlers) |
| `j1_dependency_critique/` | TypeScript | J1: the naive dependency-plus-cron design, checked against E1; imports E1's `src/` and `support/` directly |
| `e6_mcp_invoice_tool/` | Python | E6: read-only `get_invoice` MCP server with JWT auth, ownership checks, and response allowlisting |
| `p2_tracing_replay/` | Python | P2: cross-service tracing, request log, snapshots, and safe dry-run re-execution |
| `j2_secure_tool_rewrite/` | Python | J2: insecure `bad_tool.py`, secure `secure_tool.py`, and tests that distinguish them with strict xfails |

`update-1.md`, `update-2.md`, and `update-3.md` are the accompanying design write-ups.

## Commands

Run from the repository root:

- `mise run build` — installs each package's dependencies, runs both TypeScript typechecks, and runs all five test suites.
- `mise run lint` — runs both TypeScript typechecks and Python syntax compilation. There is no ESLint or Ruff setup in this repository.

Per-package commands:

- E1: `cd e1_dependencies && npm install && npm run typecheck && npm test`
- J1: `cd j1_dependency_critique && npm install && npm run typecheck && npm test`
- E6: `cd e6_mcp_invoice_tool && uv sync && uv run pytest -q`
- P2: `cd p2_tracing_replay && uv sync && uv run pytest -q`
- J2: `cd j2_secure_tool_rewrite && uv sync && uv run pytest -q`

Use `uv sync --frozen` (or `npm ci`) to verify the committed lockfiles without updating them. Only run plain `uv sync` or `npm install` when a manifest change intentionally requires a lockfile update.

Before finishing a task, run `mise run build` and `mise run lint` and report their results in the PR description.

## Testing rules

- Do not weaken, skip, or delete tests to make a change pass.
- E1 has 32 tests; J1 has 4 tests.
- E6 has 73 tests; P2 has 55 tests.
- J2 expects 36 passing tests and 21 strict xfails: the tests must pass on `secure_tool.py` and fail on `bad_tool.py`. Keep that pass/fail split intact.
- All three Python suites also pass when pytest is run with `-W error`.

## Conventions

- TypeScript targets Node.js 24 native type stripping (`erasableSyntaxOnly`), `strict`, and `nodenext` modules. Keep imports erasable and include explicit `.ts` extensions.
- Python packages require Python >= 3.10; each pins `3.10` in `.python-version` (uv downloads it if needed).
- Keep manifests and committed lockfiles (`package-lock.json`, `uv.lock`) in sync.
- Never commit generated dependencies or caches such as `node_modules/`, `.venv/`, `__pycache__/`, `.pytest_cache/`, or `.pytest-tmp/`.
- Keep `README.md` commands current for both bash and PowerShell when layout, commands, or test counts change.
- Leave the `update-*.md` write-ups unchanged unless the task explicitly asks for them.
