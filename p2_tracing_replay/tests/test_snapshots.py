import threading
from datetime import datetime, timezone

import pytest

from physarum_trace.snapshots import SnapshotStore, VersionConflict


def at(h, m):
    return datetime(2025, 3, 4, h, m, tzinfo=timezone.utc)


def test_as_of_returns_version_current_at_instant_even_after_later_writes(snaps):
    snaps.write("s", "u1", ["a"], "p1", 0, at(15, 0))
    snaps.write("s", "u1", ["a", "b"], "p1", 1, at(15, 5))
    snaps.write("s", "u1", ["a", "b", "WRONG"], "p2", 2, at(16, 0))
    got = snaps.get_as_of("s", at(15, 10), "u1")
    assert (got["version"], got["messages"], got["system_prompt"]) == (2, ["a", "b"], "p1")
    assert snaps.get_latest("s", "u1")["version"] == 3
    assert snaps.get_as_of("s", at(14, 0), "u1") is None
    assert snaps.get_as_of("s", at(15, 5), "u1")["version"] == 2  # inclusive


def test_append_only_history_preserved(snaps):
    snaps.write("s", "u1", ["a"], None, 0, at(15, 0))
    snaps.write("s", "u1", ["b"], None, 1, at(15, 1))
    assert snaps.get_as_of("s", at(15, 0), "u1")["messages"] == ["a"]


def test_expected_version_conflict(snaps):
    snaps.write("s", "u1", [], None, 0)
    with pytest.raises(VersionConflict):
        snaps.write("s", "u1", [], None, 0)  # stale: session already exists
    with pytest.raises(VersionConflict):
        snaps.write("s", "u1", [], None, 5)
    assert snaps.write("s", "u1", [], None, 1) == 2


def test_owner_check(snaps):
    snaps.write("s", "u1", ["secret"], None, 0)
    with pytest.raises(PermissionError):  # cannot claim a session id owned by someone else
        snaps.write("s", "u2", [], None, 0)
    with pytest.raises(PermissionError):  # nor append to it, even with the right version
        snaps.write("s", "u2", [], None, 1)
    with pytest.raises(PermissionError):
        snaps.get_latest("s", "u2")
    with pytest.raises(PermissionError):
        snaps.get_as_of("s", at(23, 0), "u2")
    assert snaps.get_latest("s", "u1")["version"] == 1


def test_concurrent_writers_exactly_one_conflict(db_path):
    SnapshotStore(db_path).write("s", "u1", ["base"], None, 0)
    barrier, results = threading.Barrier(2), []

    def writer(tag):
        store = SnapshotStore(db_path)
        barrier.wait()
        try:
            results.append(("ok", store.write("s", "u1", [tag], None, 1)))
        except VersionConflict:
            results.append(("conflict", None))

    ts = [threading.Thread(target=writer, args=(t,)) for t in ("x", "y")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(r[0] for r in results) == ["conflict", "ok"]
    assert SnapshotStore(db_path).get_latest("s", "u1")["version"] == 2
