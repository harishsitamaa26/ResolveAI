"""Idempotently apply the ResolveAI SQLite schema."""
from pathlib import Path
from typing import Optional, Union

from database.connection import connect, enable_wal

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
APPROVAL_MIGRATION = Path(__file__).with_name("migrations") / "002_human_approvals.sql"


def initialize_database(database_path: Optional[Union[str, Path]] = None) -> Path:
    connection = connect(database_path)
    try:
        enable_wal(connection)
        connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        connection.executescript(APPROVAL_MIGRATION.read_text(encoding="utf-8"))
        connection.commit()
    finally:
        connection.close()
    return Path(database_path or "database/resolveai.db")


if __name__ == "__main__":
    print(f"Initialized database at {initialize_database()}")
