"""Safe SQLite connection and transaction helpers for ResolveAI."""
import logging
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional, Union

from config.settings import settings

logger = logging.getLogger(__name__)


def connect(database_path: Optional[Union[str, Path]] = None) -> sqlite3.Connection:
    path = Path(database_path or settings.database_path)
    if str(path) != ":memory:":
        if not path.is_absolute():
            path = Path(__file__).resolve().parent.parent / path
        path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=settings.database_timeout_seconds)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def transaction(database_path: Optional[Union[str, Path]] = None) -> Iterator[sqlite3.Connection]:
    connection = connect(database_path)
    try:
        with connection:
            yield connection
    except sqlite3.Error:
        logger.exception("SQLite transaction failed")
        raise
    finally:
        connection.close()


@contextmanager
def connection_scope(database_path: Optional[Union[str, Path]] = None) -> Iterator[sqlite3.Connection]:
    connection = connect(database_path)
    try:
        yield connection
    finally:
        connection.close()


def enable_wal(connection: sqlite3.Connection) -> None:
    """Concurrent first opens can race on the journal change before busy_timeout applies."""
    for delay in (0.05, 0.1, 0.2, None):
        try:
            connection.execute("PRAGMA journal_mode = WAL").fetchone()
            return
        except sqlite3.OperationalError as exc:
            if delay is None or "locked" not in str(exc).lower():
                raise
            time.sleep(delay)
