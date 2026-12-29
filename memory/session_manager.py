"""Customer-scoped ownership mapping for conversation sessions and graph threads."""
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Optional

from pydantic import BaseModel
from database.connection import enable_wal
from config.settings import PROJECT_ROOT, settings


def _now():
    return datetime.now(timezone.utc).isoformat()


class SessionRecord(BaseModel):
    session_id: str
    thread_id: str
    customer_id: str
    case_id: str
    status: str
    created_at: str
    updated_at: str
    order_id: Optional[str] = None


class SessionManager:
    """Persist session ownership in the checkpoint DB, separate from business data."""
    def __init__(self, path: Optional[str] = None, *, timeout_seconds: Optional[int] = None):
        configured = Path(path or settings.checkpoint_path).expanduser()
        if not configured.is_absolute():
            configured = PROJECT_ROOT / configured
        configured.parent.mkdir(parents=True, exist_ok=True)
        timeout = timeout_seconds or settings.checkpoint_timeout_seconds
        self.path = configured
        self._lock = RLock()
        try:
            self._connection = sqlite3.connect(str(configured), timeout=timeout, check_same_thread=False)
            self._connection.row_factory = sqlite3.Row
            self._connection.execute(f"PRAGMA busy_timeout = {int(timeout * 1000)}")
            self._connection.execute("PRAGMA foreign_keys = ON")
            enable_wal(self._connection)
            self._connection.execute("BEGIN IMMEDIATE")
            self._connection.execute("""
                CREATE TABLE IF NOT EXISTS memory_sessions (
                    session_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL UNIQUE,
                    customer_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('active', 'awaiting_customer', 'awaiting_approval', 'resolved', 'escalated', 'failed', 'closed')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            self._connection.execute("CREATE INDEX IF NOT EXISTS idx_memory_sessions_customer_updated ON memory_sessions(customer_id, updated_at)")
            schema_row = self._connection.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'memory_sessions'").fetchone()
            if schema_row and "awaiting_approval" not in (schema_row["sql"] or ""):
                self._connection.execute("DROP INDEX IF EXISTS idx_memory_sessions_customer_updated")
                self._connection.execute("ALTER TABLE memory_sessions RENAME TO memory_sessions_before_approval")
                self._connection.execute("""CREATE TABLE memory_sessions (
                    session_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL UNIQUE, customer_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('active', 'awaiting_customer', 'awaiting_approval', 'resolved', 'escalated', 'failed', 'closed')),
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
                self._connection.execute("INSERT INTO memory_sessions SELECT * FROM memory_sessions_before_approval")
                self._connection.execute("DROP TABLE memory_sessions_before_approval")
                self._connection.execute("CREATE INDEX idx_memory_sessions_customer_updated ON memory_sessions(customer_id, updated_at)")
            columns = self._connection.execute("PRAGMA table_info(memory_sessions)").fetchall()
            if not any(col["name"] == "order_id" for col in columns):
                self._connection.execute("ALTER TABLE memory_sessions ADD COLUMN order_id TEXT")
            self._connection.commit()
        except (OSError, sqlite3.Error):
            if hasattr(self, "_connection"):
                self._connection.close()
            raise

    def create_session(self, customer_id: str, *, order_id=None) -> SessionRecord:
        """Create a fresh, application-generated session, thread, and case ID."""
        customer = str(customer_id).strip() if isinstance(customer_id, str) else ""
        if not customer:
            raise ValueError("Trusted customer identity is required")
        record = SessionRecord(session_id="ses_" + uuid.uuid4().hex,
                               thread_id="thr_" + uuid.uuid4().hex,
                               customer_id=customer, case_id="case_" + uuid.uuid4().hex,
                               order_id=order_id, status="active", created_at=_now(), updated_at=_now())
        with self._lock, self._connection:
            self._connection.execute("INSERT INTO memory_sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                     (record.session_id, record.thread_id, record.customer_id, record.case_id,
                                      record.status, record.created_at, record.updated_at, record.order_id))
        return record

    def get_session(self, session_id: str, customer_id: str) -> SessionRecord:
        """Return a session only when the trusted customer owns it."""
        with self._lock:
            row = self._connection.execute("SELECT * FROM memory_sessions WHERE session_id = ? AND customer_id = ?",
                                           (session_id, customer_id)).fetchone()
        if row is None:
            raise PermissionError("Session was not found for the current customer")
        return SessionRecord.model_validate(dict(row))

    def get_by_thread(self, thread_id: str, customer_id: str) -> SessionRecord:
        """Resolve an application-owned thread after verifying customer ownership."""
        with self._lock:
            row = self._connection.execute("SELECT * FROM memory_sessions WHERE thread_id = ? AND customer_id = ?",
                                           (thread_id, customer_id)).fetchone()
        if row is None:
            raise PermissionError("Session was not found for the current customer")
        return SessionRecord.model_validate(dict(row))

    def list_sessions(self, customer_id: str, *, order_id=None, limit: int = 50) -> list[SessionRecord]:
        if not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        with self._lock:
            rows = self._connection.execute("SELECT * FROM memory_sessions WHERE customer_id = ? AND (? IS NULL OR order_id = ?) ORDER BY updated_at DESC LIMIT ?",
                                            (customer_id, order_id, order_id, limit)).fetchall()
        return [SessionRecord.model_validate(dict(row)) for row in rows]

    def update_status(self, session_id: str, customer_id: str, status: str) -> SessionRecord:
        if status not in {"active", "awaiting_customer", "awaiting_approval", "resolved", "escalated", "failed", "closed"}:
            raise ValueError("Invalid session status")
        with self._lock, self._connection:
            cursor = self._connection.execute("UPDATE memory_sessions SET status = ?, updated_at = ? WHERE session_id = ? AND customer_id = ?",
                                              (status, _now(), session_id, customer_id))
            if cursor.rowcount != 1:
                raise PermissionError("Session was not found for the current customer")
        return self.get_session(session_id, customer_id)

    def start_new_case(self, session_id: str, customer_id: str) -> SessionRecord:
        """Rotate the trusted case ID while keeping this conversation/thread."""
        case_id = "case_" + uuid.uuid4().hex
        with self._lock, self._connection:
            cursor = self._connection.execute("UPDATE memory_sessions SET case_id = ?, status = 'active', updated_at = ? WHERE session_id = ? AND customer_id = ?",
                                              (case_id, _now(), session_id, customer_id))
            if cursor.rowcount != 1:
                raise PermissionError("Session was not found for the current customer")
        return self.get_session(session_id, customer_id)

    def close(self):
        with self._lock:
            if getattr(self, "_connection", None) is not None:
                self._connection.close()
                self._connection = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
