"""W3C Trace Context `traceparent` (strict, stdlib only)."""
import re
import secrets
from dataclasses import dataclass
from typing import Optional

_RE = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})")


@dataclass(frozen=True)
class TraceContext:
    trace_id: str
    span_id: str  # this hop's span
    parent_span_id: Optional[str]  # caller's span; None at the root
    flags: str = "01"


def _rand_hex(nbytes: int) -> str:
    while True:  # all-zero ids are invalid
        v = secrets.token_hex(nbytes)
        if int(v, 16):
            return v


def new_span_id() -> str:
    return _rand_hex(8)


def parse_traceparent(value) -> Optional[tuple]:
    """Return (trace_id, parent_id, flags) or None if not strictly valid."""
    if not isinstance(value, str):
        return None
    m = _RE.fullmatch(value)
    if not m or not int(m.group(1), 16) or not int(m.group(2), 16):
        return None
    return m.group(1), m.group(2), m.group(3)


def format_traceparent(trace_id: str, span_id: str, flags: str = "01") -> str:
    value = f"00-{trace_id}-{span_id}-{flags}"
    if parse_traceparent(value) is None:
        raise ValueError(f"invalid traceparent parts: {value}")
    return value


def start_trace() -> TraceContext:
    return TraceContext(_rand_hex(16), new_span_id(), None)


def continue_or_start(header) -> TraceContext:
    """Child span of an incoming traceparent; invalid/missing -> brand new trace."""
    parsed = parse_traceparent(header)
    if parsed is None:
        return start_trace()
    trace_id, parent_id, flags = parsed
    return TraceContext(trace_id, new_span_id(), parent_id, flags)
