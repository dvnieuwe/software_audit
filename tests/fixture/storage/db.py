"""Raw SQLite access for tasks. One connection per query, for simplicity."""

import sqlite3

import core.audit

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY, title TEXT, state TEXT, owner TEXT,
  steps_done INTEGER, steps_total INTEGER, updated TEXT
);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY, user TEXT, action TEXT, at TEXT
);
"""


def connect():
    """Open a fresh connection to the tasks database."""
    from core.config import DB_PATH
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def execute(sql: str) -> None:
    """Run one SQL statement and commit it."""
    conn = connect()
    conn.execute(sql)
    conn.commit()
    conn.close()


def init_db() -> None:
    """Create tables if they do not exist yet."""
    conn = connect()
    conn.executescript(SCHEMA)
    conn.close()


def list_task_ids() -> list[int]:
    """Return every task id, oldest first."""
    conn = connect()
    rows = conn.execute("SELECT id FROM tasks ORDER BY id").fetchall()
    conn.close()
    return [r["id"] for r in rows]


def fetch_task(task_id: int, owner: str = "system") -> dict:
    """Return one task row for `owner`; the read is audited."""
    conn = connect()
    row = conn.execute(
        f"SELECT * FROM tasks WHERE id = {task_id} AND owner = '{owner}'"
    ).fetchone()
    conn.close()
    core.audit.record_access(owner, f"read task {task_id}")
    return dict(row) if row else None
