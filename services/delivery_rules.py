"""Delivery facts shared by chat, eligibility checks and approval transactions."""
import re
import sqlite3
from datetime import date

from database.repository import get_customer_order, get_shipment, list_support_tickets


def _day(value):
    try:
        return date.fromisoformat(value[:10])
    except (ValueError, TypeError):
        return None


def delivery_age(order, shipment, today):
    """Missing tracking is allowed for order-only refunds. Contradictory tracking is not."""
    placed = _day(order["order_date"])
    delivered = _day(order["delivered_at"])
    if (order["order_status"] not in {"delivered", "returned"} or not placed or not delivered
            or not placed <= delivered <= today):
        return None
    if shipment is not None and (shipment["shipment_status"] not in {"delivered", "returned"}
                                 or _day(shipment["actual_delivery"]) != delivered):
        return None
    return (today - delivered).days


def shipment_in_transaction(db, order_id):
    return db.execute("SELECT shipment_status, actual_delivery FROM shipments WHERE order_id=?",
                      (order_id,)).fetchone()


def delay_ticket(context, order_id):
    tickets = list_support_tickets(context.database_path, order_id=order_id, customer_id=context.customer_id,
                                   complaint_type="late_delivery")
    return next((row for row in tickets if row["ticket_status"] in {"open", "in_progress", "escalated"}), None)


def tracking_summary(order, shipment, today, *, context=None):
    """Interpret dates on every lookup, including old demo data."""
    if order["order_status"] == "cancelled":
        return "This order was cancelled. There is no active delivery estimate."
    if not shipment:
        return "There is no carrier update for this order. I can’t confirm a delivery estimate."
    if delivery_age(order, shipment, today) is not None:
        return (f"{shipment['carrier']} reports {shipment['shipment_status']}. "
                f"Order {order['order_id']} was delivered on {order['delivered_at'][:10]}.")
    if (order["delivered_at"] or shipment["actual_delivery"] or
            shipment["shipment_status"] in {"delivered", "returned"}):
        return "The order and carrier records do not confirm a consistent delivery date. Please contact support."
    status = shipment["shipment_status"].replace("_", " ")
    prefix = f"{shipment['carrier']} reports “{status}”. "
    if status == "label created":
        prefix += "Carrier pickup has not been confirmed. "
    eta = _day(shipment["estimated_delivery"])
    if not eta or status == "lost":
        return prefix + "There is no reliable delivery estimate."
    days = (today - eta).days
    if days > 0:
        unit = "day" if days == 1 else "days"
        advice = ""
        if context:
            ticket = delay_ticket(context, order["order_id"])
            if ticket:
                status = ticket["ticket_status"].replace("_", " ")
                advice = f" Delivery ticket {ticket['ticket_id']} is {status}."
            else:
                advice = " You can request a carrier investigation here."
        return (prefix + f"The original estimate was {eta}. Delivery is {days} {unit} overdue. "
                f"There is no confirmed new date.{advice}")
    return prefix + ("Delivery is estimated for today." if days == 0 else f"Estimated delivery is {eta}.")


def damage_report(text):
    return bool(re.search(r"\b(damag(?:e|ed)|broken|crushed|defective|shattered|replacement)\b", text, re.I)
                and not re.search(r"\b(policy|policies)\b", text, re.I))


def tracking_request(text):
    return bool(not re.search(r"\b(policy|policies)\b", text, re.I)
                and re.search(r"\b(where is|where’s|where's|track|tracking|delivery date|when will|order status|eta)\b",
                              text, re.I))


def receipt_reply(text):
    if re.search(r"\b(no|not|never|haven['’]t|didn['’]t|hasn['’]t|did not)\b", text, re.I):
        return "denied"
    if re.search(r"^yes\b|\bI (?:have |did )?(?:receive[d]?|got) (?:it|the package|my order)\b", text, re.I):
        return "confirmed"
    return None


def receipt_check(context, order_id, complaint, pending_order):
    """Resolve a conflicting damage report before model-selected actions can write."""
    base = {"order_id": order_id, "complaint_type": "damaged_product", "receipt_order": None}
    try:
        order = get_customer_order(context.customer_id, order_id, context.database_path)
        shipment = get_shipment(context.customer_id, order_id, context.database_path)
    except sqlite3.Error:
        return {**base, "case_status": "failed", "error": {"code": "DELIVERY_LOOKUP_FAILED",
                "message": "Delivery lookup failed."}, "final_response": "I couldn’t check delivery. Please try again."}
    if not order:
        return {**base, "case_status": "awaiting_customer", "missing_information": ["order_id"],
                "final_response": "I couldn’t verify this order. Please check the order number."}
    if delivery_age(order, shipment, date.today()) is not None:
        return None
    reply = receipt_reply(complaint) if pending_order == order_id else None
    if reply == "confirmed":
        return {**base, "requires_human_review": True, "approval_required": True,
                "approval_status": "pending", "pending_action": "human_review",
                "escalation_reason": "Customer confirmed receipt of a damaged item but delivery is unverified. Check the carrier records."}
    summary = tracking_summary(order, shipment, date.today())
    if reply == "denied":
        return {**base, "case_status": "awaiting_customer", "missing_information": ["delivery_issue"],
                "final_response": "Thanks for clarifying. I won’t open a damage claim. " +
                                  summary +
                                  " Would you like help with a missing delivery?"}
    return {**base, "receipt_order": order_id, "case_status": "awaiting_customer",
            "missing_information": ["receipt_confirmation"],
            "final_response": summary +
                              f" I can’t verify delivery of {order_id}. Did you physically receive this order? "
                              "If so, when did it arrive?"}
