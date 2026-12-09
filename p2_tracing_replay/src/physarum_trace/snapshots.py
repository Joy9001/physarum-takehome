"""Append-only versioned memory snapshots (replaces upsert-in-place of session_context)."""
import json
from datetime import datetime, timezone

from . import db
from .timeutil import iso, require_aware


class VersionConflict(Exception):
    pass


class SnapshotStore:
    def __init__(self, path):
        self.path = path
        db.connect(path).close()

    def write(self, session_id: str, user_id: str, messages: list, system_prompt=None,
              expected_version: int = 0, created_at: datetime = None) -> int:
        """Append version expected_version+1. expected_version=0 creates the session."""
        created_at = require_aware(created_at or datetime.now(timezone.utc))
        conn = db.connect(self.path)
        try:
            conn.execute("BEGIN IMMEDIATE")  # serialize writers; the PK is a second line of defence
            try:
                row = conn.execute("SELECT user_id, MAX(version) AS v FROM snapshots WHERE session_id=?",
                                   (session_id,)).fetchone()
                if row["v"] is not None and row["user_id"] != user_id:
                    raise PermissionError("Session context belongs to a different user")
                current = row["v"] or 0
                if current != expected_version:
                    raise VersionConflict(f"expected version {expected_version}, current is {current}")
                conn.execute("INSERT INTO snapshots VALUES (?,?,?,?,?,?)",
                             (session_id, current + 1, user_id, json.dumps(messages), system_prompt, iso(created_at)))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            return current + 1
        finally:
            conn.close()

    def _read(self, session_id, user_id, sql, params):
        conn = db.connect(self.path)
        try:
            owner = conn.execute("SELECT user_id FROM snapshots WHERE session_id=? LIMIT 1", (session_id,)).fetchone()
            if owner is not None and owner["user_id"] != user_id:
                raise PermissionError("Session context belongs to a different user")
            r = conn.execute(sql, params).fetchone()
            if r is None:
                return None
            d = dict(r)
            d["messages"] = json.loads(d["messages"])
            return d
        finally:
            conn.close()

    def get_latest(self, session_id: str, user_id: str):
        return self._read(session_id, user_id,
                          "SELECT * FROM snapshots WHERE session_id=? ORDER BY version DESC LIMIT 1", (session_id,))

    def get_as_of(self, session_id: str, instant: datetime, user_id: str):
        """The version that was current at `instant` (created_at <= instant)."""
        return self._read(session_id, user_id,
                          "SELECT * FROM snapshots WHERE session_id=? AND created_at<=? ORDER BY version DESC LIMIT 1",
                          (session_id, iso(instant)))
