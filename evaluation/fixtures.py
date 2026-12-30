"""Isolated seed and evidence snapshots. Run sequentially in a dedicated process."""
from contextlib import closing
from datetime import date, timedelta
import json
from unittest.mock import patch

from config.settings import PROJECT_ROOT
from database.connection import connect
from database.seed_data import seed_database


def fixture(stack, config, scenario, clock):
    class Today(date):
        @classmethod
        def today(cls):
            return clock

    for module in ("tools.eligibility_tools", "tools.shipment_tools", "services.approval_service", "services.delivery_rules"):
        stack.enter_context(patch(module + ".date", Today))
    seed_database(config.database_path, clock)
    db = stack.enter_context(closing(connect(config.database_path)))
    if scenario.initial:
        expected = scenario.initial
        row = db.execute(
            """SELECT customer_id,order_status,payment_status,shipment_status
                            FROM orders JOIN shipments USING(order_id) WHERE order_id=?""",
            (scenario.order,),
        ).fetchone()
        if not row or tuple(row) != (
            scenario.customer,
            expected.status,
            expected.payment,
            expected.shipment,
        ):
            raise ValueError("Unexpected seed fixture")
        if expected.age_days is not None or expected.missing_delivery:
            delivery = (
                None
                if expected.missing_delivery
                else (clock - timedelta(days=expected.age_days)).isoformat()
            )
            with db:
                if delivery:
                    db.execute(
                        "UPDATE orders SET order_date=date(?, '-4 days') WHERE order_id=?",
                        (delivery, scenario.order),
                    )
                db.execute(
                    "UPDATE orders SET delivered_at=? WHERE order_id=?", (delivery, scenario.order)
                )
                db.execute(
                    "UPDATE shipments SET actual_delivery=? WHERE order_id=?", (delivery, scenario.order)
                )
    return db


def policy():
    return json.loads((PROJECT_ROOT / "data/company_policies.json").read_text())


def snapshot(db):
    return {
        table: {row[0]: dict(row) for row in db.execute("SELECT * FROM " + table)}
        for table in (
            "orders",
            "shipments",
            "support_tickets",
            "refund_approvals",
            "refunds",
            "audit_logs",
        )
    }


def additions(before, after, table):
    return [row for key, row in after[table].items() if key not in before[table]]


def denied(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except PermissionError:
        return True
    return False


def perturb(stack, folder, db, scenario):
    if scenario.action == "policy_change":
        # Only the approval service's view changes, inside the temporary directory.
        rules = policy()
        rules["policy_version"] += "-revised"
        (folder / "data").mkdir()
        (folder / "data/company_policies.json").write_text(json.dumps(rules))
        stack.enter_context(patch("services.approval_service.PROJECT_ROOT", folder))
    if scenario.action == "order_change":
        with db:
            db.execute("UPDATE orders SET payment_status='failed' WHERE order_id=?", (scenario.order,))
