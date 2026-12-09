from datetime import datetime, time, timedelta, timezone

import pytest

from physarum_trace import request_log as rl
from physarum_trace.timeutil import bucket_of, local_to_utc, yesterday_at
from physarum_trace.context import Caller
from physarum_trace.traceparent import start_trace

from helpers import DEBUGGER

U1, U2 = Caller("u1"), Caller("u2")


def rec(log, user, when, kind="request", **kw):
    ctx = start_trace()
    log.record(ctx, service="agent", user_id=user, kind=kind, started_at=when, **kw)
    return ctx.trace_id


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def test_bucket_boundary_spans_two_buckets(log):
    a = rec(log, "u1", utc(2025, 3, 4, 15, 50))
    b = rec(log, "u1", utc(2025, 3, 4, 16, 3))
    rec(log, "u1", utc(2025, 3, 4, 16, 6))  # outside +10 min
    found = log.find_requests(U1, utc(2025, 3, 4, 15, 55), timedelta(minutes=10))
    assert [r["trace_id"] for r in found] == [a, b]
    assert log.last_buckets == ["2025-03-04T15", "2025-03-04T16"]


def test_day_boundary(log):
    a = rec(log, "u1", utc(2025, 3, 4, 23, 58))
    b = rec(log, "u1", utc(2025, 3, 5, 0, 3))
    found = log.find_requests(U1, utc(2025, 3, 4, 23, 59), timedelta(minutes=10))
    assert [r["trace_id"] for r in found] == [a, b]
    assert log.last_buckets == ["2025-03-04T23", "2025-03-05T00"]


def test_user_isolation_and_kind_filter(log):
    mine = rec(log, "u1", utc(2025, 3, 4, 15, 10))
    rec(log, "u2", utc(2025, 3, 4, 15, 10))
    rec(log, "u1", utc(2025, 3, 4, 15, 10), kind="llm_call")  # not a request
    found = log.find_requests(U1, utc(2025, 3, 4, 15, 10))
    assert [r["trace_id"] for r in found] == [mine]


def test_query_touches_only_expected_buckets(log, db_path, monkeypatch):
    for h in (13, 14, 15, 16, 17, 18):  # seed neighbours that must NOT be read
        rec(log, "u1", utc(2025, 3, 4, h, 55))
    rec(log, "u1", utc(2025, 3, 5, 15, 55))
    statements = []
    real = rl.db.connect

    def spy(path):
        conn = real(path)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(rl.db, "connect", spy)
    log.find_requests(U1, utc(2025, 3, 4, 15, 55), timedelta(minutes=10))
    selects = [s for s in statements if s.startswith("SELECT * FROM spans")]
    assert len(selects) == 2
    assert "bucket='2025-03-04T15'" in selects[0] and "bucket='2025-03-04T16'" in selects[1]
    joined = " ".join(selects)
    for other in ("T13", "T14", "T17", "T18", "03-05"):
        assert other not in joined


def test_user_bucket_index_is_used(log, db_path):
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(db_path)) as conn:
        plan = conn.execute("EXPLAIN QUERY PLAN SELECT * FROM spans WHERE user_id=? AND bucket=? AND started_at BETWEEN ? AND ?",
                            ("u", "b", "a", "z")).fetchall()
        assert "idx_spans_user_bucket_ts" in str(plan)
        plan = conn.execute("EXPLAIN QUERY PLAN SELECT * FROM spans WHERE bucket=? AND started_at BETWEEN ? AND ?",
                            ("b", "a", "z")).fetchall()
        assert "idx_spans_bucket_ts" in str(plan)


def test_naive_datetime_rejected(log):
    with pytest.raises(ValueError):
        log.find_requests(U1, datetime(2025, 3, 4, 15, 10))
    with pytest.raises(ValueError):
        rec(log, "u1", datetime(2025, 3, 4, 15, 10))


def test_yesterday_at_normal_and_no_dst_zone():
    now = utc(2025, 1, 15, 12, 0)
    assert yesterday_at(15, 10, "America/New_York", now) == utc(2025, 1, 14, 20, 10)
    assert yesterday_at(15, 10, "Asia/Kolkata", now) == utc(2025, 1, 14, 9, 40)


def test_yesterday_at_local_date_not_utc_date():
    # 01:00 UTC on the 15th is still the 14th in New York, so "yesterday" is the 13th
    assert yesterday_at(15, 10, "America/New_York", utc(2025, 1, 15, 1, 0)) == utc(2025, 1, 13, 20, 10)


def test_dst_transition_days():
    ny = "America/New_York"
    # spring forward 2025-03-09: 15:10 is EDT (UTC-4); the day before it is EST (UTC-5)
    assert yesterday_at(15, 10, ny, utc(2025, 3, 10, 18, 0)) == utc(2025, 3, 9, 19, 10)
    assert yesterday_at(15, 10, ny, utc(2025, 3, 9, 18, 0)) == utc(2025, 3, 8, 20, 10)
    # fall back 2025-11-02: 15:10 is EST (UTC-5); the day before it is EDT
    assert yesterday_at(15, 10, ny, utc(2025, 11, 3, 18, 0)) == utc(2025, 11, 2, 20, 10)
    assert yesterday_at(15, 10, ny, utc(2025, 11, 2, 18, 0)) == utc(2025, 11, 1, 19, 10)
    # the two instants are 23h / 25h apart in UTC terms, not 24h
    assert local_to_utc(datetime(2025, 3, 9).date(), time(15, 10), ny) - local_to_utc(
        datetime(2025, 3, 8).date(), time(15, 10), ny) == timedelta(hours=23)


def test_end_to_end_yesterday_in_tz(log):
    when = yesterday_at(15, 10, "America/New_York", utc(2025, 3, 10, 18, 0))  # DST day
    tid = rec(log, "u1", when + timedelta(minutes=2))
    assert bucket_of(when) == "2025-03-09T19"
    assert [r["trace_id"] for r in log.find_requests(U1, when)] == [tid]


def test_payload_truncation_marker(db_path):
    log = rl.RequestLog(db_path, max_payload_chars=100)
    tid = rec(log, "u1", utc(2025, 3, 4, 15, 10), inputs={"big": "x" * 1000}, outputs={"ok": 1})
    row = log.get_trace(tid, U1)[0]
    assert row["inputs"]["_truncated"] is True and row["inputs"]["original_chars"] > 1000
    assert len(row["inputs"]["preview"]) == 100
    assert row["outputs"] == {"ok": 1}


def test_prompt_is_content_addressed_and_params_stored(log):
    t1 = rec(log, "u1", utc(2025, 3, 4, 15, 10), kind="llm_call", system_prompt="be nice", model="m",
             params={"temperature": 0.1, "max_tokens": 5, "seed": 3})
    t2 = rec(log, "u1", utc(2025, 3, 4, 15, 11), kind="llm_call", system_prompt="be nice")
    r1, r2 = log.get_trace(t1, U1)[0], log.get_trace(t2, U1)[0]
    assert r1["prompt_version"] == r2["prompt_version"] == rl.prompt_hash("be nice")
    assert log.get_prompt(r1["prompt_version"]) == "be nice"
    assert r1["params"] == {"temperature": 0.1, "max_tokens": 5, "seed": 3}


def test_tool_side_effect_flag_and_kind_validation(log):
    t = rec(log, "u1", utc(2025, 3, 4, 15, 10), kind="tool_call", tool_name="send_email", side_effect=True)
    assert log.get_trace(t, U1)[0]["side_effect"] is True
    with pytest.raises(ValueError):
        rec(log, "u1", utc(2025, 3, 4, 15, 10), kind="bogus")


def test_reads_are_scoped_to_caller_or_debugger(log):
    when = utc(2025, 3, 4, 15, 10)
    tid = rec(log, "u1", when)
    assert log.find_requests(U2, when) == []  # u2 searching their own requests sees nothing of u1
    with pytest.raises(PermissionError):
        log.find_requests(U2, when, user_id="u1")
    assert [r["trace_id"] for r in log.find_requests(DEBUGGER, when, user_id="u1")] == [tid]
    # someone else's trace reads exactly like a missing one
    assert log.get_trace(tid, U2) == [] == log.get_trace("f" * 32, U2)
    assert len(log.get_trace(tid, DEBUGGER)) == 1 and len(log.get_trace(tid, U1)) == 1


def test_reads_require_a_verified_caller(log):
    tid = rec(log, "u1", utc(2025, 3, 4, 15, 10))
    for bad in ("u1", None):
        with pytest.raises(PermissionError):
            log.get_trace(tid, bad)
        with pytest.raises(PermissionError):
            log.find_requests(bad, utc(2025, 3, 4, 15, 10))
