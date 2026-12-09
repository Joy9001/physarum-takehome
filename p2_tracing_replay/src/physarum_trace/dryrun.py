"""Dry-run re-execution of a recorded trace. Side-effecting tools are never invoked."""
import difflib
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Optional

from .context import Caller
from .request_log import RequestLog
from .snapshots import SnapshotStore
from .timeutil import parse_iso
from .traceparent import start_trace

STUB = {"dry_run_blocked": True}


@dataclass(frozen=True)
class Tool:
    fn: Callable
    side_effect: bool


class ToolRegistry:
    def __init__(self):
        self._tools = {}

    def register(self, name: str, fn: Callable, side_effect: bool) -> None:
        self._tools[name] = Tool(fn, side_effect)

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)


@dataclass
class RebuiltRequest:
    trace_id: str
    user_id: str
    user_input: Any
    session_id: Optional[str]
    system_prompt: Optional[str]
    model: Optional[str]
    params: dict
    memory: list  # snapshot as of the trace's start, NOT the current one
    memory_version: Optional[int]
    retrievals: list  # recorded retrieval results


@dataclass
class DryRunReport:
    original_trace_id: str
    dry_run_trace_id: Optional[str]
    recorded_answer: Any
    new_answer: Any
    answer_changed: bool
    answer_diff: str
    blocked_calls: list = field(default_factory=list)
    divergences: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def dry_run_trace(log: RequestLog, snapshots: SnapshotStore, trace_id: str, caller: Caller,
                  agent: Callable, tools: ToolRegistry, *, live_llm: Callable = None,
                  allow_live_tools=frozenset(), record: bool = True) -> DryRunReport:
    """agent(req, llm, call_tool) -> answer.  llm(messages) -> str;  call_tool(name, **args) -> result.

    live_llm(messages, model, params) is optional; default serves recorded llm outputs in order.
    allow_live_tools: names of READ-ONLY tools that may run live instead of serving recorded output.
    """
    spans = log.get_trace(trace_id, caller)  # [] if missing OR not the caller's (debuggers see all)
    span_ids = {s["span_id"] for s in spans}
    # entry hop: its parent is outside this trace's recorded spans (None, or an upstream caller)
    roots = [s for s in spans if s["kind"] == "request" and s["parent_span_id"] not in span_ids]
    if not roots:
        raise LookupError(f"no recorded request for trace {trace_id}")  # same for foreign traces
    root = roots[0]
    user_id = root["user_id"]  # the trace owner: memory is read as of their session, rows filed under them

    llm_spans = [s for s in spans if s["kind"] == "llm_call"]
    tool_spans = [s for s in spans if s["kind"] == "tool_call"]
    warnings, divergences, blocked = [], [], []

    def out(s, key):
        o = s["outputs"] or {}
        if o.get("_truncated"):
            warnings.append(f"recorded output of {s['kind']} span {s['span_id']} was truncated")
            return None
        return o.get(key)

    first_llm = llm_spans[0] if llm_spans else None
    prompt = log.get_prompt(first_llm["prompt_version"]) if first_llm and first_llm["prompt_version"] else None
    if first_llm and prompt is None:
        warnings.append("prompt text for recorded prompt_version not found")
    inputs = root["inputs"] or {}
    session_id = inputs.get("session_id")
    snap = snapshots.get_as_of(session_id, parse_iso(root["started_at"]), user_id) if session_id else None
    req = RebuiltRequest(
        trace_id=trace_id, user_id=user_id, user_input=inputs.get("user_input"), session_id=session_id,
        system_prompt=prompt, model=first_llm["model"] if first_llm else None,
        params=(first_llm["params"] or {}) if first_llm else {},
        memory=snap["messages"] if snap else [], memory_version=snap["version"] if snap else None,
        retrievals=[out(s, "results") for s in spans if s["kind"] == "retrieval"],
    )

    llm_calls = iter(llm_spans)
    recorded_tools = {}
    for s in tool_spans:
        recorded_tools.setdefault(s["tool_name"], []).append(s)
    originally_side_effecting = {s["tool_name"] for s in tool_spans if s["side_effect"]}

    def llm(messages):
        rec = next(llm_calls, None)
        if rec is None:
            divergences.append({"type": "extra_llm_call", "detail": "agent made more LLM calls than recorded"})
            if live_llm is None:
                return ""
        elif (rec["inputs"] or {}).get("messages") not in (None, messages):
            divergences.append({"type": "llm_input_changed", "span_id": rec["span_id"]})
        if live_llm is not None:
            model = rec["model"] if rec else req.model
            return live_llm(messages, model, (rec["params"] if rec else req.params) or {})
        return out(rec, "text")

    def call_tool(name, **args):
        recs = recorded_tools.get(name)
        if recs is None:
            divergences.append({"type": "tool_not_in_original", "tool": name})
            rec = None
        else:
            rec = recs.pop(0) if recs else None
            if rec is None:
                divergences.append({"type": "extra_tool_call", "tool": name})
        tool = tools.get(name)
        # fail closed: undeclared tools, or tools the original run flagged, count as side-effecting
        if tool is None or tool.side_effect or name in originally_side_effecting:
            blocked.append({"tool": name, "args": args, "reason": "undeclared" if tool is None else "side_effect"})
            return dict(STUB, tool=name)
        if name in allow_live_tools:
            return tool.fn(**args)
        return out(rec, "result") if rec else None

    new_answer = agent(req, llm, call_tool)

    for name, left in recorded_tools.items():
        if left:
            divergences.append({"type": "original_tool_not_called", "tool": name, "count": len(left)})
    for _ in llm_calls:
        divergences.append({"type": "original_llm_call_not_made"})

    recorded_answer = (root["outputs"] or {}).get("answer")
    diff = "\n".join(difflib.unified_diff(str(recorded_answer).splitlines(), str(new_answer).splitlines(),
                                          "recorded", "dry-run", lineterm=""))
    new_trace = None
    if record:  # new trace id + dry_run flag; the original trace's rows are never touched
        ctx = start_trace()
        new_trace = ctx.trace_id
        log.record(ctx, service="dry-run", user_id=user_id, kind="request", dry_run=True,
                   inputs={"user_input": req.user_input, "dry_run_of": trace_id, "requested_by": caller.user_id},
                   outputs={"answer": new_answer})
        for b in blocked:
            log.record(ctx, service="dry-run", user_id=user_id, kind="tool_call", dry_run=True,
                       tool_name=b["tool"], side_effect=True, inputs={"args": b["args"]}, outputs={"blocked": True})
    return DryRunReport(trace_id, new_trace, recorded_answer, new_answer, recorded_answer != new_answer,
                        diff, blocked, divergences, warnings)

