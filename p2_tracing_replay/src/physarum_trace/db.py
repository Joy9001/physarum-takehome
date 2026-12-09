"""sqlite stand-in. One connection per operation so threads/processes can share a file."""
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS spans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  trace_id TEXT NOT NULL, span_id TEXT NOT NULL, parent_span_id TEXT,
  service TEXT NOT NULL, user_id TEXT, kind TEXT NOT NULL,
  started_at TEXT NOT NULL,          -- UTC, fixed width
  bucket TEXT NOT NULL,              -- UTC hour 'YYYY-MM-DDTHH' (GSI partition key shape)
  inputs TEXT, outputs TEXT,         -- JSON, size-capped
  model TEXT, params TEXT, prompt_version TEXT,
  tool_name TEXT, side_effect INTEGER,
  dry_run INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_spans_user_bucket_ts ON spans (user_id, bucket, started_at);
CREATE INDEX IF NOT EXISTS idx_spans_bucket_ts ON spans (bucket, started_at);
CREATE INDEX IF NOT EXISTS idx_spans_trace ON spans (trace_id);
CREATE TABLE IF NOT EXISTS prompts (prompt_version TEXT PRIMARY KEY, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS snapshots (
  session_id TEXT NOT NULL, version INTEGER NOT NULL, user_id TEXT NOT NULL,
  messages TEXT NOT NULL, system_prompt TEXT, created_at TEXT NOT NULL,
  PRIMARY KEY (session_id, version)  -- append-only: rows are never updated
);
"""


def connect(path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)  # autocommit; we BEGIN explicitly
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
    except BaseException:
        conn.close()  # don't leak the handle if schema setup fails (e.g. locked/corrupt file)
        raise
    return conn
