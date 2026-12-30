"""Insert reproducible fictional demo records without overwriting existing data."""
from datetime import date, datetime, timedelta
from typing import Optional, Union
import os
from pathlib import Path

from database.connection import connect
from database.init_db import initialize_database

NAMES = ["Avery Quinn", "Blake Morgan", "Casey Rivera", "Devon Parker", "Elliot Reed", "Finley Brooks", "Gray Ellis", "Harper Lane", "Indigo Cole", "Jordan Vale", "Kai Rowan", "Logan Sage", "Micah Stone", "Noel Avery", "Oakley Wynn", "Parker Jules", "Quinn Taylor", "Riley Arden", "Sage Hollis", "Tatum Gray"]
PRODUCTS = ["Wireless Headphones", "Travel Mug", "Desk Lamp", "Canvas Backpack", "Bluetooth Speaker", "Cotton Throw", "Ceramic Planter", "Running Jacket"]


def seed_database(database_path: Optional[Union[str, Path]] = None, reference_date: Optional[date] = None) -> None:
    initialize_database(database_path)
    reference_date = reference_date or date.fromisoformat(os.getenv("SEED_REFERENCE_DATE", date.today().isoformat()))
    now = reference_date.isoformat() + "T12:00:00Z"
    db = connect(database_path)
    try:
        with db:
            for i, name in enumerate(NAMES, 1):
                db.execute("INSERT OR IGNORE INTO customers VALUES (?, ?, ?, ?, ?, ?)", (f"CUST{i:04d}", name, f"customer{i:04d}@example.com", f"+1-555-01{i:02d}", "active", now))
            statuses = ["shipped", "delivered", "processing", "cancelled", "delivered", "shipped", "returned", "delivered"]
            for i in range(1, 41):
                order_id = f"ORD{1000+i}"
                customer_id = f"CUST{((i-1) % 20)+1:04d}"
                status = statuses[i-1] if i <= 8 else ["processing", "shipped", "delivered", "cancelled", "returned"][i % 5]
                order_day = reference_date - timedelta(days=(i * 3) % 50)
                if status == "processing":
                    order_day = reference_date - timedelta(days=i % 3)
                elif status == "shipped" and i % 4 == 0:
                    order_day = reference_date - timedelta(days=5)
                delivered = min(reference_date, order_day + timedelta(days=4)).isoformat() if status in ("delivered", "returned") else None
                payment = "refunded" if status == "returned" else ("pending" if status == "processing" else ("failed" if status == "cancelled" else "paid"))
                db.execute("INSERT OR IGNORE INTO orders VALUES (?, ?, ?, ?, ?, 'USD', ?, ?, ?, ?, ?, ?)", (order_id, customer_id, PRODUCTS[(i-1) % len(PRODUCTS)], (i % 3)+1, 1299 + i * 375, status, order_day.isoformat(), delivered, payment, now, now))
                if i <= 30:
                    ship_status = {"delivered": "delivered", "returned": "returned", "cancelled": "label_created", "processing": "label_created"}.get(status, ["in_transit", "delayed", "lost", "label_created"][i % 4])
                    estimated = (order_day + timedelta(days=5 + (i % 4))).isoformat()
                    actual = delivered if ship_status in ("delivered", "returned") else None
                    db.execute("INSERT OR IGNORE INTO shipments VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (f"SHIP{i:04d}", order_id, ["Northstar Parcel", "Cedar Courier", "Maple Post"][i % 3], f"DEMO-TRACK-{i:05d}", ship_status, estimated, actual, now))
            complaint_types = ["late_delivery", "damaged_product", "lost_shipment", "refund_request", "cancellation", "return", "billing", "fraud_concern", "missing_item", "other", "late_delivery", "damaged_product", "refund_request", "lost_shipment", "other"]
            ticket_statuses = ["open", "in_progress", "pending_approval", "resolved", "escalated"]
            for i, kind in enumerate(complaint_types, 1):
                cid = f"CUST{i:04d}"
                oid = f"ORD{1001+i-1:04d}"
                status = ticket_statuses[(i-1) % len(ticket_statuses)]
                db.execute("INSERT OR IGNORE INTO support_tickets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (f"TICK{i:04d}", cid, oid, kind, f"Fictional demo complaint about {kind.replace('_', ' ')} for {oid}.", ["low", "normal", "high", "urgent"][i % 4], "negative" if i % 3 else "very_negative", status, "Demo case resolved" if status == "resolved" else None, "Sensitive or fraud concern" if status == "escalated" else None, f"seed-ticket-{i:04d}", now, now))
            for i in range(1, 6):
                db.execute("INSERT OR IGNORE INTO refunds VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (f"REF{i:04d}", f"ORD{1000+i:04d}", f"TICK{i:04d}", 1299 + i * 375, "Fictional demo refund request", "approved" if i == 1 else "pending", "simulated" if i == 1 else "requested", "Demo Approver" if i == 1 else None, now if i == 1 else None, f"seed-refund-{i:04d}", now, now))
    finally:
        db.close()


if __name__ == "__main__":
    seed_database()
    print("Inserted fictional demo records where IDs were not already present.")
