"""Check ResolveAI database schema, sample data, policies, and referential integrity."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config.settings import settings
from database.connection import connect
from database.init_db import initialize_database
from database.seed_data import seed_database


def verify() -> bool:
    try:
        initialize_database()
        seed_database()
        db = connect()
        expected = {"customers", "orders", "shipments", "support_tickets", "refunds", "audit_logs"}
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = expected - tables
        if missing:
            raise RuntimeError(f"Missing tables: {sorted(missing)}")
        print("PASS: database connectivity and six tables")
        for table in sorted(expected):
            count = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            print(f"  {table}: {count}")
        violations = db.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise RuntimeError("Foreign key violations found")
        print("PASS: foreign key integrity")
        customer = db.execute("SELECT customer_id FROM customers WHERE customer_id='CUST0001'").fetchone()
        order = db.execute("SELECT order_id FROM orders WHERE order_id='ORD1001' AND customer_id='CUST0001'").fetchone()
        shipment = db.execute("SELECT shipment_id FROM shipments WHERE order_id='ORD1001'").fetchone()
        if not (customer and order and shipment):
            raise RuntimeError("Known customer, order, or shipment is missing")
        print("PASS: known customer, order, and shipment lookup")
        db.close()
        policy_path = Path(__file__).resolve().parents[1] / "data/company_policies.json"
        policies = json.loads(policy_path.read_text(encoding="utf-8"))
        if policies["refund_eligibility"]["window_days_from_delivery"] != 30:
            raise RuntimeError("Refund policy could not be validated")
        print("PASS: company policies loaded")
        print("DATABASE VERIFICATION: PASS")
        return True
    except Exception as exc:
        print(f"DATABASE VERIFICATION: FAIL ({type(exc).__name__}: {exc})", file=sys.stderr)
        return False


if __name__ == "__main__":
    raise SystemExit(0 if verify() else 1)
