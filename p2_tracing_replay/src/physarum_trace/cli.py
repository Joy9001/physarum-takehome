"""trace-dry-run --db FILE --trace-id T --user-id U [--debugger] --agent module:fn --tools module:REGISTRY

Operator tool: it opens the database file directly, so whoever runs it can already read every row.
The identity flags only apply the same owner/debugger scoping as the API; they are not authentication.
An HTTP surface must build the Caller from the verified auth context (context.get_caller()).
"""
import argparse
import importlib
import json

from .context import DEBUGGER_ROLE, Caller
from .dryrun import dry_run_trace
from .request_log import RequestLog
from .snapshots import SnapshotStore


def _load(spec: str):
    mod, attr = spec.split(":")
    return getattr(importlib.import_module(mod), attr)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="trace-dry-run", description="Safely re-run a recorded trace (no side effects).")
    p.add_argument("--db", required=True)
    p.add_argument("--trace-id", required=True)
    p.add_argument("--user-id", required=True, help="act as this user (owner scoping)")
    p.add_argument("--debugger", action="store_true", help=f"act with the {DEBUGGER_ROLE} role (any user's trace)")
    p.add_argument("--agent", required=True, help="module:function(req, llm, call_tool)")
    p.add_argument("--tools", required=True, help="module:ToolRegistry instance")
    p.add_argument("--live-llm", help="module:function(messages, model, params); default serves recorded outputs")
    p.add_argument("--allow-live-tool", action="append", default=[], help="read-only tool name allowed to run live")
    a = p.parse_args(argv)
    report = dry_run_trace(RequestLog(a.db), SnapshotStore(a.db), a.trace_id,
                           Caller(a.user_id, frozenset({DEBUGGER_ROLE}) if a.debugger else frozenset()), _load(a.agent), _load(a.tools),
                           live_llm=_load(a.live_llm) if a.live_llm else None,
                           allow_live_tools=frozenset(a.allow_live_tool))
    print(json.dumps(report.to_dict(), indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
