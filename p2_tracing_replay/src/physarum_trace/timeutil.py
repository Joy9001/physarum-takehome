"""UTC instants and hour buckets."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc


def require_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("timezone-aware datetime required")
    return dt.astimezone(UTC)


def iso(dt: datetime) -> str:
    """Fixed-width UTC string; lexicographic order == chronological order."""
    return require_aware(dt).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def bucket_of(dt: datetime) -> str:
    return require_aware(dt).strftime("%Y-%m-%dT%H")


def buckets_between(start: datetime, end: datetime) -> list:
    cur = require_aware(start).replace(minute=0, second=0, microsecond=0)
    end = require_aware(end)
    out = []
    while cur <= end:
        out.append(cur.strftime("%Y-%m-%dT%H"))
        cur += timedelta(hours=1)
    return out


def local_to_utc(day: date, at: time, tz: str) -> datetime:
    """Wall-clock time in `tz` -> UTC instant.

    shortcut: a wall time skipped by a spring-forward gap resolves with fold=0 (zoneinfo
    semantics) and an ambiguous fall-back time resolves to its first occurrence.
    """
    return datetime.combine(day, at, tzinfo=ZoneInfo(tz)).astimezone(UTC)


def yesterday_at(hour: int, minute: int, tz: str, now: datetime = None) -> datetime:
    """"Yesterday HH:MM in tz" -> UTC instant. `now` defaults to the current time."""
    now = require_aware(now) if now else datetime.now(UTC)
    today_local = now.astimezone(ZoneInfo(tz)).date()
    return local_to_utc(today_local - timedelta(days=1), time(hour, minute), tz)


def parse_iso(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
