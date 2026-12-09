import pytest

from physarum_trace.traceparent import continue_or_start, format_traceparent, parse_traceparent

T, P = "0af7651916cd43dd8448eb211c80319c", "b7ad6b7169203331"


def test_parse_valid_and_roundtrip():
    h = f"00-{T}-{P}-01"
    assert parse_traceparent(h) == (T, P, "01")
    assert format_traceparent(T, P, "01") == h


@pytest.mark.parametrize("bad", [
    None, "", 123, f"01-{T}-{P}-01", f"ff-{T}-{P}-01", f"00-{'0' * 32}-{P}-01", f"00-{T}-{'0' * 16}-01",
    f"00-{T.upper()}-{P}-01", f"00-{T}-{P}-0G", f"00-{T[:-1]}-{P}-01", f"00-{T}-{P}-01-extra", f" 00-{T}-{P}-01",
    f"00-{T}-{P}-1", f"00-{T}-{P}-01\n", "garbage",
])
def test_invalid_starts_new_trace_never_crashes(bad):
    assert parse_traceparent(bad) is None
    ctx = continue_or_start(bad)
    assert ctx.parent_span_id is None and len(ctx.trace_id) == 32 and ctx.trace_id != T


def test_valid_header_becomes_child_span():
    ctx = continue_or_start(f"00-{T}-{P}-00")
    assert (ctx.trace_id, ctx.parent_span_id, ctx.flags) == (T, P, "00")
    assert ctx.span_id != P and len(ctx.span_id) == 16


def test_format_rejects_invalid_parts():
    with pytest.raises(ValueError):
        format_traceparent("0" * 32, P)
