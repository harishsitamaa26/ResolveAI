from datetime import date, timedelta
import sqlite3

import pytest

from database.seed_data import seed_database
from services.delivery_rules import delivery_age, tracking_summary


def test_seed_has_realistic_timelines(tmp_path):
    today = date(2026, 12, 30)
    path = tmp_path / "calendar.db"
    seed_database(path, today)
    with sqlite3.connect(path) as db:
        rows = db.execute("""SELECT order_date, delivered_at, actual_delivery, estimated_delivery,
                            shipment_status FROM orders JOIN shipments USING(order_id)""").fetchall()
    estimates = set()
    for placed, delivered, actual, eta, status in rows:
        assert placed <= today.isoformat() and placed <= eta
        assert delivered == actual
        if delivered:
            assert placed <= delivered <= today.isoformat()
        elif status in ("in_transit", "delayed", "label_created"):
            estimates.add((eta > today.isoformat()) - (eta < today.isoformat()))
    assert estimates == {-1, 0, 1}


@pytest.mark.parametrize("offset,expected", [(-32, "32 days overdue"), (0, "today"), (3, "2027-01-02")])
def test_estimate_uses_current_day(offset, expected):
    today = date(2026, 12, 30)
    order = dict(order_status="shipped", order_date="2026-11-20", delivered_at=None)
    shipment = dict(shipment_status="label_created", actual_delivery=None, carrier="Maple Post",
                    estimated_delivery=(today + timedelta(days=offset)).isoformat())
    assert expected in tracking_summary(order, shipment, today)


def test_conflicting_and_future_delivery_dates_are_unverified():
    today = date(2026, 12, 30)
    order = dict(order_status="delivered", order_date="2026-12-11", delivered_at="2026-12-29")
    shipment = dict(shipment_status="in_transit", actual_delivery=None)
    assert delivery_age(order, shipment, today) is None
    order["delivered_at"] = "2026-12-31"
    assert delivery_age(order, None, today) is None
