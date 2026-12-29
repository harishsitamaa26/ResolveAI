import sqlite3

import pytest

from database.connection import connect
from database.init_db import initialize_database
from database.repository import (create_audit_log, create_support_ticket, get_customer,
    get_customer_order, get_customer_ticket_history, get_refund_request, get_shipment,
    get_support_ticket, update_ticket_status)
from database.seed_data import seed_database


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "repository.db"
    seed_database(path)
    return path


def ticket(**overrides):
    data = dict(ticket_id="TNEW", customer_id="CUST0001", order_id="ORD1001", complaint_type="late_delivery", description="Where is it?", priority="normal", sentiment="negative", ticket_status="open", idempotency_key="idem-new")
    data.update(overrides)
    return data


def test_customer_order_shipment_and_ownership(db_path):
    assert get_customer("CUST0001", db_path)["email"].endswith("@example.com")
    assert get_customer_order("CUST0001", "ORD1001", db_path)["amount_cents"] == 1674
    assert get_customer_order("CUST0002", "ORD1001", db_path) is None
    assert get_customer_order("CUST0001' OR 1=1 --", "ORD1001", db_path) is None
    assert get_shipment("CUST0001", "ORD1001", db_path)["shipment_status"]
    assert get_shipment("CUST0002", "ORD1001", db_path) is None


def test_ticket_idempotency_ownership_and_status(db_path):
    first = create_support_ticket(ticket(), db_path)
    duplicate = create_support_ticket(ticket(ticket_id="OTHER"), db_path)
    assert first["ticket_id"] == duplicate["ticket_id"] == "TNEW"
    assert get_support_ticket("CUST0002", "TNEW", db_path) is None
    assert update_ticket_status("CUST0001", "TNEW", "resolved", resolution="Guidance sent", database_path=db_path)
    assert get_support_ticket("CUST0001", "TNEW", db_path)["resolution"] == "Guidance sent"
    assert len(get_customer_ticket_history("CUST0001", db_path)) >= 1
    with pytest.raises(PermissionError):
        create_support_ticket(ticket(ticket_id="TOTHER", idempotency_key="idem-new", customer_id="CUST0002"), db_path)
    with pytest.raises(PermissionError):
        create_support_ticket(ticket(ticket_id="TWRONG", idempotency_key="idem-wrong", order_id="ORD1002"), db_path)


def test_refund_lookup_audit_and_transaction_rollback(db_path):
    assert get_refund_request("CUST0001", "REF0001", db_path)["amount_cents"] == 1674
    assert get_refund_request("CUST0002", "REF0001", db_path) is None
    log_id = create_audit_log("session-test", "lookup", "success", {"order": "ORD1001"}, "CUST0001", db_path)
    db = connect(db_path)
    assert db.execute("SELECT action FROM audit_logs WHERE log_id=?", (log_id,)).fetchone()[0] == "lookup"
    db.close()
    with pytest.raises(sqlite3.IntegrityError):
        with connect(db_path) as conn:
            conn.execute("INSERT INTO customers VALUES ('BROKEN','Name','customer0001@example.com','x','active','now')")
            conn.execute("INSERT INTO orders VALUES ('ROLLBACK','DOES-NOT-EXIST','X',1,100,'USD','processing','2026-01-01',NULL,'pending','x','x')")
    db = connect(db_path)
    assert db.execute("SELECT 1 FROM customers WHERE customer_id='BROKEN'").fetchone() is None
    assert db.execute("SELECT 1 FROM orders WHERE order_id='ROLLBACK'").fetchone() is None
    db.close()
