"""
simulator/database.py
-----------------------
Thin SQLite access layer. Handles schema creation and insert/read operations
for raw activity logs. Other modules (stream_processor, dashboard) read from
here rather than touching SQLite directly, so the schema only lives in one place.

CONNECTION STRATEGY (performance note):
  A single, lazily-created, persistent connection is reused across calls
  within a process instead of opening a fresh connection per call. This
  matters because closing a SQLite connection forces a WAL checkpoint
  (merging the write-ahead log back into the main DB file), which is
  expensive. Profiling showed mark_processed() costing ~3.6ms/call with a
  fresh connection opened and closed each time, vs ~0.03ms/call (124x
  faster) when reusing one persistent connection and only committing (not
  closing) after each write. Each write still calls commit() immediately,
  so crash-safety is unaffected -- WAL + synchronous=NORMAL still makes
  every committed write durable; only the (expensive, unnecessary) extra
  step of closing/reopening the connection between calls is removed.

  This is safe for this project because every entry point (main.py,
  dashboard reads, etc.) is a separate OS process with its own connection --
  there's no cross-process connection sharing here, just avoiding
  open/close churn WITHIN a single process's lifetime.
"""

import sqlite3
import atexit
from typing import Optional, List, Dict, Any

from config import DB_PATH
from logger_setup import get_logger

logger = get_logger("simulator.database")

SCHEMA = """
CREATE TABLE IF NOT EXISTS logs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id     TEXT NOT NULL,
    role            TEXT NOT NULL,
    login_hour      INTEGER NOT NULL,
    action_type     TEXT NOT NULL,
    account_type    TEXT NOT NULL,
    access_count    INTEGER NOT NULL,
    ip_address      TEXT NOT NULL,
    session_id      TEXT NOT NULL,
    timestamp       TEXT NOT NULL,
    processed       INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_logs_processed ON logs(processed);
CREATE INDEX IF NOT EXISTS idx_logs_employee ON logs(employee_id);
"""

_connection: Optional[sqlite3.Connection] = None


def _get_persistent_connection() -> sqlite3.Connection:
    """Lazily create (once per process) and return the shared connection."""
    global _connection
    if _connection is None:
        _connection = sqlite3.connect(DB_PATH, check_same_thread=False)
        _connection.row_factory = sqlite3.Row
        # WAL mode + synchronous=NORMAL: each commit is still durably written
        # to the write-ahead log (so a process crash or Ctrl+C cannot lose or
        # duplicate already-committed rows), but without the default DELETE
        # journal mode's full fsync-per-commit cost. The only data WAL+NORMAL
        # can lose is the single most recent transaction in the event of an
        # OS-level crash/power loss (not a process kill) -- an acceptable
        # tradeoff here.
        _connection.execute("PRAGMA journal_mode=WAL")
        _connection.execute("PRAGMA synchronous=NORMAL")
        atexit.register(close_connection)
    return _connection


def close_connection():
    """
    Explicitly close the persistent connection (triggers a final WAL
    checkpoint). Registered automatically at process exit via atexit, so
    callers don't strictly need to call this themselves -- but short-lived
    scripts that want a clean shutdown earlier can call it directly.
    """
    global _connection
    if _connection is not None:
        try:
            _connection.commit()
        except sqlite3.Error:
            pass
        _connection.close()
        _connection = None


def init_db():
    """Create the logs table if it doesn't exist yet."""
    conn = _get_persistent_connection()
    conn.executescript(SCHEMA)
    conn.commit()
    logger.info(f"Database initialized at {DB_PATH}")


def insert_log(log: Dict[str, Any]) -> int:
    """Insert a single log row and return its new row id."""
    conn = _get_persistent_connection()
    cursor = conn.execute(
        """
        INSERT INTO logs (employee_id, role, login_hour, action_type, account_type,
                           access_count, ip_address, session_id, timestamp, processed)
        VALUES (:employee_id, :role, :login_hour, :action_type, :account_type,
                :access_count, :ip_address, :session_id, :timestamp, 0)
        """,
        log,
    )
    conn.commit()
    return cursor.lastrowid


def insert_logs_bulk(logs: List[Dict[str, Any]]):
    """Insert many logs at once (used for historical/seed data)."""
    conn = _get_persistent_connection()
    conn.executemany(
        """
        INSERT INTO logs (employee_id, role, login_hour, action_type, account_type,
                           access_count, ip_address, session_id, timestamp, processed)
        VALUES (:employee_id, :role, :login_hour, :action_type, :account_type,
                :access_count, :ip_address, :session_id, :timestamp, 0)
        """,
        logs,
    )
    conn.commit()
    logger.info(f"Bulk-inserted {len(logs)} historical logs")


def fetch_unprocessed_logs(limit: int = 1) -> List[sqlite3.Row]:
    """Fetch the oldest N logs that haven't been processed yet (FIFO order)."""
    conn = _get_persistent_connection()
    return conn.execute(
        "SELECT * FROM logs WHERE processed = 0 ORDER BY id ASC LIMIT ?",
        (limit,),
    ).fetchall()


def mark_processed(log_id: int):
    conn = _get_persistent_connection()
    conn.execute("UPDATE logs SET processed = 1 WHERE id = ?", (log_id,))
    conn.commit()


def mark_processed_bulk(log_ids: List[int]):
    """Mark many rows processed in a single transaction/commit."""
    if not log_ids:
        return
    conn = _get_persistent_connection()
    conn.executemany(
        "UPDATE logs SET processed = 1 WHERE id = ?",
        [(lid,) for lid in log_ids],
    )
    conn.commit()


def fetch_all_logs_for_employee(employee_id: str) -> List[sqlite3.Row]:
    conn = _get_persistent_connection()
    return conn.execute(
        "SELECT * FROM logs WHERE employee_id = ? ORDER BY id ASC",
        (employee_id,),
    ).fetchall()


def fetch_recent_logs(limit: int = 100) -> List[sqlite3.Row]:
    conn = _get_persistent_connection()
    return conn.execute(
        "SELECT * FROM logs ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()


def count_logs(processed: Optional[int] = None) -> int:
    conn = _get_persistent_connection()
    if processed is None:
        row = conn.execute("SELECT COUNT(*) as c FROM logs").fetchone()
    else:
        row = conn.execute("SELECT COUNT(*) as c FROM logs WHERE processed = ?", (processed,)).fetchone()
    return row["c"]
