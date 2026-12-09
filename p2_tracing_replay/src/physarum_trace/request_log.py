"""Request-log store: per hop/step records + hour-bucketed time lookup."""
import hashlib
import json
from datetime import datetime, timedelta, timezone

from . import db
from .context import Caller
from .timeutil import bucket_of, buckets_between, iso, require_aware
from .traceparent import TraceContext

KINDS = {"llm_call", "tool_call", "retrieval", "memory_read", "request"}
MAX_PAYLOAD_CHARS = 8192


def cap_json(obj, limit: int = MAX_PAYLOAD_CHARS):
    """JSON-encode; if too large store an explicit marker instead of silently cutting."""
    if obj is None:
        return None
    s = json.dumps(obj, default=str, sort_keys=True)
    if len(s) <= limit:
        return s
    return json.dumps({"_truncated": True, "original_chars": len(s), "preview": s[:limit]})


def prompt_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _row(r) -> dict:
    d = dict(r)
    for k in ("inputs", "outputs", "params"):
        d[k] = json.loads(d[k]) if d[k] is not None else None
    d["side_effect"] = None if d["side_effect"] is None else bool(d["side_effect"])
    d["dry_run"] = bool(d["dry_run"])
    return d


class RequestLog:
    def __init__(self, path, max_payload_chars: int = MAX_PAYLOAD_CHARS):
        self.path = path
        self.max_payload_chars = max_payload_chars
        self.last_buckets: list = []  # buckets touched by the most recent find_requests
        db.connect(path).close()

    def record(self, ctx: TraceContext, *, service, user_id, kind, started_at=None, inputs=None,
               outputs=None, model=None, params=None, system_prompt=None, tool_name=None,
               side_effect=None, dry_run=False) -> None:
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind!r}")
        started_at = require_aware(started_at or datetime.now(timezone.utc))
        pv = prompt_hash(system_prompt) if system_prompt is not None else None
        cap = self.max_payload_chars
        conn = db.connect(self.path)
        try:
            if pv:  # prompt text is stored whole: content-addressed, truncating would break the hash
                conn.execute("INSERT OR IGNORE INTO prompts VALUES (?, ?)", (pv, system_prompt))
            conn.execute(
                "INSERT INTO spans (trace_id, span_id, parent_span_id, service, user_id, kind, started_at,"
                " bucket, inputs, outputs, model, params, prompt_version, tool_name, side_effect, dry_run)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ctx.trace_id, ctx.span_id, ctx.parent_span_id, service, user_id, kind, iso(started_at),
                 bucket_of(started_at), cap_json(inputs, cap), cap_json(outputs, cap), model,
                 cap_json(params, cap), pv, tool_name, None if side_effect is None else int(side_effect),
                 int(dry_run)),
            )
        finally:
            conn.close()

    def get_prompt(self, prompt_version: str):
        conn = db.connect(self.path)
        try:
            r = conn.execute("SELECT text FROM prompts WHERE prompt_version=?", (prompt_version,)).fetchone()
            return r["text"] if r else None
        finally:
            conn.close()

    def get_trace(self, trace_id: str, caller: Caller, include_dry_run: bool = False) -> list:
        """All spans of a trace, if `caller` owns it or is a debugger.

        A trace the caller may not read returns [] exactly like a missing one (no existence leak).
        Owner = user_id of the entry span (the request span whose parent is outside the trace).
        """
        if not isinstance(caller, Caller):
            raise PermissionError("a verified caller is required")
        conn = db.connect(self.path)
        try:
            q = "SELECT * FROM spans WHERE trace_id=?" + ("" if include_dry_run else " AND dry_run=0")
            spans = [_row(r) for r in conn.execute(q + " ORDER BY started_at, id", (trace_id,))]
        finally:
            conn.close()
        if caller.is_debugger:
            return spans
        ids = {s["span_id"] for s in spans}
        entry = [s for s in spans if s["kind"] == "request" and s["parent_span_id"] not in ids]
        owner = (entry or spans or [{}])[0].get("user_id")
        return spans if owner == caller.user_id else []

    def find_requests(self, caller: Caller, around: datetime, window: timedelta = timedelta(minutes=10),
                      include_dry_run: bool = False, user_id: str = None) -> list:
        """Entry `request` spans (one per request, not per hop) for a user within around +/- window.

        One indexed query per hour bucket. The entry span is the request span whose parent is not a
        span of the same trace (its parent may be an upstream caller's span, so it is not always NULL).
        """
        if not isinstance(caller, Caller):
            raise PermissionError("a verified caller is required")
        user_id = user_id or caller.user_id  # another user's requests only for the debugger role
        if user_id != caller.user_id and not caller.is_debugger:
            raise PermissionError("only the trace-debugger role may search other users' requests")
        lo, hi = require_aware(around) - window, require_aware(around) + window
        self.last_buckets = buckets_between(lo, hi)
        conn = db.connect(self.path)
        try:
            out = []
            for b in self.last_buckets:
                out += [_row(r) for r in conn.execute(
                    "SELECT * FROM spans WHERE user_id=? AND bucket=? AND started_at BETWEEN ? AND ?"
                    " AND kind='request' AND (dry_run=0 OR ?)"
                    " AND NOT EXISTS (SELECT 1 FROM spans p WHERE p.trace_id=spans.trace_id"
                    " AND p.span_id=spans.parent_span_id) ORDER BY started_at, id",
                    (user_id, b, iso(lo), iso(hi), int(include_dry_run)))]
            return out
        finally:
            conn.close()
