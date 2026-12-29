from datetime import date
import sqlite3

import pytest

from database.connection import connect
from database.init_db import initialize_database
from database.seed_data import seed_database


def test_initialization_constraints_and_idempotence(tmp_path):
    path = tmp_path / "nested" / "test.db"
    initialize_database(path)
    db = connect(path)
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"customers", "orders", "shipments", "support_tickets", "refunds", "audit_logs"} <= tables
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO orders VALUES ('BAD', 'MISSING', 'Thing', 1, 100, 'USD', 'processing', '2026-01-01', NULL, 'pending', 'x', 'x')")
    db.close()
    initialize_database(path)
    assert connect(path).execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_seed_counts_and_preserves_existing_resolution(tmp_path):
    path = tmp_path / "seed.db"
    seed_database(path, date(2026, 12, 23))
    db = connect(path)
    assert [db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in ("customers", "orders", "shipments", "support_tickets", "refunds")] == [20, 40, 30, 15, 5]
    db.execute("UPDATE support_tickets SET resolution='Keep me' WHERE ticket_id='TICK0001'")
    db.commit()
    db.close()
    seed_database(path, date(2026, 12, 23))
    db = connect(path)
    assert db.execute("SELECT resolution FROM support_tickets WHERE ticket_id='TICK0001'").fetchone()[0] == "Keep me"
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    db.close()


def test_amounts_are_integer_cents_and_checks_apply(tmp_path):
    path = tmp_path / "money.db"
    seed_database(path)
    db = connect(path)
    value = db.execute("SELECT amount_cents FROM orders WHERE order_id='ORD1001'").fetchone()[0]
    assert isinstance(value, int)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE orders SET amount_cents=-1 WHERE order_id='ORD1001'")
    db.close()
