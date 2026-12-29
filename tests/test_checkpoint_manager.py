import sqlite3
import pytest

from memory.checkpoint_manager import CheckpointManager, CheckpointStorageError


def test_checkpoint_database_lifecycle_and_restart(tmp_path):
    path = tmp_path / "memory" / "checkpoints.db"
    first = CheckpointManager(path)
    assert first.connection_open
    first.saver.setup()
    first.close()
    assert first.connection_open is False

    second = CheckpointManager(path)
    assert second.connection_open
    with sqlite3.connect(path) as connection:
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"checkpoints", "writes"} <= names
    second.close()
    with pytest.raises(CheckpointStorageError):
        _ = second.saver


def test_corrupted_checkpoint_database_fails_without_memory_fallback(tmp_path):
    path = tmp_path / "corrupted.db"
    path.write_bytes(b"not a sqlite database")
    with pytest.raises(CheckpointStorageError, match="unavailable or corrupted"):
        CheckpointManager(path)
