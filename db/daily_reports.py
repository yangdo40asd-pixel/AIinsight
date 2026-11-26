"""Persistent report runs and the app inbox, separate from chat sessions."""
from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3


_SCHEMA = """
CREATE TABLE IF NOT EXISTS report_runs (
    report_id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    attempted_at REAL NOT NULL,
    claim TEXT NOT NULL,
    last_error TEXT,
    payload TEXT,
    delivered_at TEXT
)
"""


class DailyReportStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                connection.execute(_SCHEMA)
                yield connection
        finally:
            connection.close()

    def claim(self, report_id: str, claim: str, now: datetime, retry_seconds: int) -> bool:
        """Atomically reserve a new run, a failed run, or an expired reservation."""
        timestamp = now.timestamp()
        with self._connect() as connection:
            result = connection.execute("""
                INSERT INTO report_runs (report_id, state, attempted_at, claim)
                VALUES (?, 'collecting', ?, ?)
                ON CONFLICT(report_id) DO UPDATE SET
                    state = 'collecting', attempted_at = excluded.attempted_at,
                    claim = excluded.claim, last_error = NULL
                WHERE report_runs.state IN ('collecting', 'collection_failed')
                    AND report_runs.attempted_at <= ?
                """, (report_id, timestamp, claim, timestamp - retry_seconds))
            return result.rowcount == 1

    def state(self, report_id: str) -> str | None:
        if not self.path.exists():
            return None
        with self._connect() as connection:
            row = connection.execute("SELECT state FROM report_runs WHERE report_id = ?", (report_id,)).fetchone()
        return row["state"] if row else None

    def collection_failed(self, report_id: str, claim: str, reason: str) -> None:
        with self._connect() as connection:
            connection.execute("""
                UPDATE report_runs SET state = 'collection_failed', last_error = ?
                WHERE report_id = ? AND claim = ? AND state = 'collecting'
                """, (reason, report_id, claim))

    def save(self, report: dict, claim: str) -> bool:
        with self._connect() as connection:
            result = connection.execute("""
                UPDATE report_runs SET state = 'ready', payload = ?, last_error = NULL
                WHERE report_id = ? AND claim = ? AND state = 'collecting'
                """, (json.dumps(report, ensure_ascii=False), report["id"], claim))
            return result.rowcount == 1

    def pending_delivery(self) -> list[str]:
        if not self.path.exists():
            return []
        with self._connect() as connection:
            rows = connection.execute("""
                SELECT report_id FROM report_runs WHERE state IN ('ready', 'delivery_failed') ORDER BY report_id
                """).fetchall()
        return [row["report_id"] for row in rows]

    def publish_to_inbox(self, report_id: str, now: datetime) -> None:
        """Make a saved report visible to readers in one durable update."""
        with self._connect() as connection:
            connection.execute("""
                UPDATE report_runs SET state = 'delivered', delivered_at = ?, last_error = NULL
                WHERE report_id = ? AND state IN ('ready', 'delivery_failed') AND payload IS NOT NULL
                """, (now.isoformat(), report_id))

    def delivery_failed(self, report_id: str) -> None:
        with self._connect() as connection:
            connection.execute("""
                UPDATE report_runs SET state = 'delivery_failed', last_error = 'inbox_write_failed'
                WHERE report_id = ? AND state IN ('ready', 'delivery_failed')
                """, (report_id,))

    def list_inbox(self, limit: int = 14) -> list[dict]:
        if not self.path.exists():
            return []
        with self._connect() as connection:
            rows = connection.execute("""
                SELECT payload, delivered_at FROM report_runs WHERE state = 'delivered'
                ORDER BY report_id DESC LIMIT ?
                """, (limit,)).fetchall()
        return [dict(json.loads(row["payload"]), deliveredAt=row["delivered_at"]) for row in rows]

    def recent_runs(self, limit: int = 14) -> list[dict]:
        if not self.path.exists():
            return []
        with self._connect() as connection:
            rows = connection.execute("""
                SELECT report_id, state, last_error, delivered_at FROM report_runs
                ORDER BY report_id DESC LIMIT ?
                """, (limit,)).fetchall()
        return [dict(row) for row in rows]
