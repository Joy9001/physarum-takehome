import pytest

from physarum_trace.request_log import RequestLog
from physarum_trace.snapshots import SnapshotStore


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "trace.db"


@pytest.fixture
def log(db_path):
    return RequestLog(db_path)


@pytest.fixture
def snaps(db_path):
    return SnapshotStore(db_path)
