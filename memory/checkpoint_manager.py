"""Lifecycle-safe owner for the LangGraph SQLite checkpointer connection."""
import logging
import sqlite3
from pathlib import Path
from threading import RLock
from typing import Optional, Union

from langgraph.checkpoint.sqlite import SqliteSaver
from database.connection import enable_wal
from config.settings import PROJECT_ROOT, settings

logger = logging.getLogger(__name__)


class CheckpointStorageError(RuntimeError):
    """Persistent checkpoint storage could not be opened or initialized."""


class CheckpointManager:
    """Keep SqliteSaver and its SQLite connection alive as one managed resource."""
    def __init__(self, path: Optional[Union[str, Path]] = None, *, timeout_seconds: Optional[int] = None):
        configured = Path(path or settings.checkpoint_path).expanduser()
        if not configured.is_absolute():
            configured = PROJECT_ROOT / configured
        self.path = configured
        self.timeout_seconds = timeout_seconds or settings.checkpoint_timeout_seconds
        self._lock = RLock()
        self._connection = None
        self._saver = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(str(self.path), timeout=self.timeout_seconds, check_same_thread=False)
            connection.execute(f"PRAGMA busy_timeout = {int(self.timeout_seconds * 1000)}")
            connection.execute("PRAGMA foreign_keys = ON")
            enable_wal(connection)
            self._saver = SqliteSaver(connection)
            self._saver.setup()
            self._connection = connection
        except (OSError, sqlite3.Error) as exc:
            if "connection" in locals():
                connection.close()
            logger.error("Could not initialize checkpoint storage (%s)", type(exc).__name__)
            raise CheckpointStorageError("Persistent checkpoint storage is unavailable or corrupted.") from exc

    @property
    def saver(self) -> SqliteSaver:
        if self._saver is None or self._connection is None:
            raise CheckpointStorageError("Checkpoint manager is closed.")
        return self._saver

    @property
    def connection_open(self) -> bool:
        if self._connection is None:
            return False
        try:
            self._connection.execute("SELECT 1")
            return True
        except sqlite3.Error:
            return False

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                try:
                    self._connection.close()
                finally:
                    self._connection = None
                    self._saver = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()


def create_checkpointer(path: Optional[Union[str, Path]] = None, *, timeout_seconds: Optional[int] = None):
    """Return an open manager; callers must retain and close the manager."""
    return CheckpointManager(path, timeout_seconds=timeout_seconds)
