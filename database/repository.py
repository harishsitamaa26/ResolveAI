"""Validated, customer-scoped repository operations. No arbitrary SQL interface."""
from typing import Any, Dict, List, Optional, TypedDict, Union
from pathlib import Path
import json
import uuid

from database.connection import connect
from database.init_db import initialize_database


class TicketInput(TypedDict):
    ticket_id: str
    customer_id: str
    order_id: Optional[str]
    complaint_type: str
    description: str
    priority: str
    sentiment: str
    ticket_status: str
    idempotency_key: str


def _required(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _row(row) -> Optional[Dict[str, Any]]:
    return dict(row) if row is not None else None


def get_customer(customer_id: str, database_path=None) -> Optional[Dict[str, Any]]:
    customer_id = _required(customer_id, "customer_id")
    db = connect(database_path)
    try:
        return _row(db.execute("SELECT * FROM customers WHERE customer_id = ?", (customer_id,)).fetchone())
    finally:
        db.close()


def list_customers(database_path=None) -> List[Dict[str, Any]]:
    """List only fictional demo identity fields needed by the local UI."""
    db = connect(database_path)
    try:
        return [dict(row) for row in db.execute(
            "SELECT customer_id, name, account_status FROM customers ORDER BY customer_id")]
    finally:
        db.close()


def get_customer_order(customer_id: str, order_id: str, database_path=None) -> Optional[Dict[str, Any]]:
    customer_id, order_id = _required(customer_id, "customer_id"), _required(order_id, "order_id")
    db = connect(database_path)
    try:
        return _row(db.execute("SELECT * FROM orders WHERE customer_id = ? AND order_id = ?", (customer_id, order_id)).fetchone())
    finally:
        db.close()


def list_customer_orders(customer_id: str, database_path=None, *, limit: int = 50) -> List[Dict[str, Any]]:
    """List a customer's order references for UI choices; never crosses ownership."""
    if not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    db = connect(database_path)
    try:
        return [dict(row) for row in db.execute(
            "SELECT order_id, product_name, order_status, payment_status, delivered_at "
            "FROM orders WHERE customer_id = ? ORDER BY order_date DESC, order_id DESC LIMIT ?",
            (_required(customer_id, "customer_id"), limit))]
    finally:
        db.close()


def get_shipment(customer_id: str, order_id: str, database_path=None) -> Optional[Dict[str, Any]]:
    order = get_customer_order(customer_id, order_id, database_path)
    if order is None:
        return None
    db = connect(database_path)
    try:
        return _row(db.execute("SELECT * FROM shipments WHERE order_id = ?", (order_id,)).fetchone())
    finally:
        db.close()


def get_customer_ticket_history(customer_id: str, database_path=None) -> List[Dict[str, Any]]:
    customer_id = _required(customer_id, "customer_id")
    db = connect(database_path)
    try:
        return [dict(row) for row in db.execute("SELECT * FROM support_tickets WHERE customer_id = ? ORDER BY created_at, ticket_id", (customer_id,))]
    finally:
        db.close()


def list_support_tickets(database_path=None, *, order_id=None, customer_id: Optional[str] = None,
                         status: Optional[str] = None, complaint_type: Optional[str] = None,
                         priority: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
    """Return safe ticket fields with explicit optional filters."""
    if not 1 <= limit <= 2000:
        raise ValueError("limit must be between 1 and 2000")
    clauses, values = [], []
    for field, value in (("customer_id", customer_id), ("order_id", order_id), ("ticket_status", status),
                         ("complaint_type", complaint_type), ("priority", priority)):
        if value:
            clauses.append(f"{field} = ?")
            values.append(value)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    db = connect(database_path)
    try:
        query = ("SELECT ticket_id, customer_id, order_id, complaint_type, priority, ticket_status, "
                 "resolution, created_at, updated_at, idempotency_key FROM support_tickets" + where +
                 " ORDER BY updated_at DESC, ticket_id LIMIT ?")
        return [dict(row) for row in db.execute(query, (*values, limit))]
    finally:
        db.close()


def create_support_ticket(ticket: TicketInput, database_path=None) -> Dict[str, Any]:
    required_fields = ("ticket_id", "customer_id", "complaint_type", "description", "priority", "sentiment", "ticket_status", "idempotency_key")
    values = {field: _required(ticket.get(field), field) for field in required_fields}
    order_id = ticket.get("order_id")
    created_at = ticket.get("created_at") or __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
    db = connect(database_path)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM support_tickets WHERE idempotency_key = ?", (values["idempotency_key"],)).fetchone()
            if existing:
                if existing["customer_id"] != values["customer_id"]:
                    raise PermissionError("Idempotency key belongs to another customer")
                return dict(existing)
            if order_id is not None:
                owned = db.execute("SELECT 1 FROM orders WHERE order_id = ? AND customer_id = ?", (order_id, values["customer_id"])).fetchone()
                if not owned:
                    raise PermissionError("Order does not belong to customer")
            db.execute("INSERT INTO support_tickets (ticket_id, customer_id, order_id, complaint_type, description, priority, sentiment, ticket_status, idempotency_key, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (values["ticket_id"], values["customer_id"], order_id, values["complaint_type"], values["description"], values["priority"], values["sentiment"], values["ticket_status"], values["idempotency_key"], created_at, created_at))
            return dict(db.execute("SELECT * FROM support_tickets WHERE ticket_id = ?", (values["ticket_id"],)).fetchone())
    finally:
        db.close()


def get_support_ticket(customer_id: str, ticket_id: str, database_path=None) -> Optional[Dict[str, Any]]:
    db = connect(database_path)
    try:
        return _row(db.execute("SELECT * FROM support_tickets WHERE customer_id = ? AND ticket_id = ?", (_required(customer_id, "customer_id"), _required(ticket_id, "ticket_id"))).fetchone())
    finally:
        db.close()


def update_ticket_status(customer_id: str, ticket_id: str, ticket_status: str, *, order_id=None, resolution: Optional[str] = None, escalation_reason: Optional[str] = None, database_path=None) -> bool:
    allowed = {
        "open": {"in_progress", "pending_approval", "resolved", "escalated", "closed"},
        "in_progress": {"pending_approval", "resolved", "escalated", "closed"},
        "pending_approval": {"in_progress", "resolved", "escalated", "closed"},
        "escalated": {"in_progress", "resolved", "closed"},
        "resolved": {"closed"},
        "closed": set(),
    }
    db = connect(database_path)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT order_id, ticket_status FROM support_tickets WHERE customer_id = ? AND ticket_id = ?", (_required(customer_id, "customer_id"), _required(ticket_id, "ticket_id"))).fetchone()
            if row is None or (order_id and row["order_id"] != order_id):
                return False
            if ticket_status not in allowed.get(row["ticket_status"], set()):
                raise ValueError("Invalid ticket status transition")
            cursor = db.execute("UPDATE support_tickets SET ticket_status = ?, resolution = COALESCE(?, resolution), escalation_reason = COALESCE(?, escalation_reason), updated_at = datetime('now') WHERE customer_id = ? AND ticket_id = ?", (_required(ticket_status, "ticket_status"), resolution, escalation_reason, _required(customer_id, "customer_id"), _required(ticket_id, "ticket_id")))
            return cursor.rowcount == 1
    finally:
        db.close()


def get_refund_request(customer_id: str, refund_id: str, database_path=None) -> Optional[Dict[str, Any]]:
    db = connect(database_path)
    try:
        return _row(db.execute("SELECT r.* FROM refunds r JOIN orders o ON o.order_id = r.order_id WHERE o.customer_id = ? AND r.refund_id = ?", (_required(customer_id, "customer_id"), _required(refund_id, "refund_id"))).fetchone())
    finally:
        db.close()


def get_refundable_balance(customer_id: str, order_id: str, database_path=None) -> Optional[Dict[str, Any]]:
    """Return verified order balance after simulated refunds and active reservations."""
    db = connect(database_path)
    try:
        # Read reservations and executions from the same snapshot during approval.
        db.execute("BEGIN")
        order = db.execute("SELECT order_id, customer_id, amount_cents, currency FROM orders WHERE customer_id = ? AND order_id = ?", (_required(customer_id, "customer_id"), _required(order_id, "order_id"))).fetchone()
        if order is None:
            return None
        refunded, simulated = db.execute("""
            SELECT COALESCE(SUM(amount_cents), 0),
                   COALESCE(SUM(CASE WHEN refund_status='simulated' THEN amount_cents END), 0)
            FROM refunds WHERE order_id = ? AND refund_status IN ('requested', 'simulated')
        """, (order_id,)).fetchone()
        reserved = db.execute("SELECT COALESCE(SUM(requested_amount_cents), 0) FROM refund_approvals WHERE order_id = ? AND approval_status IN ('pending', 'approved') AND execution_status != 'simulated'", (order_id,)).fetchone()[0]
        return {"order_id": order_id, "order_amount_cents": int(order["amount_cents"]),
                "simulated_amount_cents": int(simulated),
                "refunded_amount_cents": int(refunded), "reserved_amount_cents": int(reserved),
                "eligible_amount_cents": max(0, int(order["amount_cents"]) - int(refunded) - int(reserved)),
                "currency": order["currency"]}
    finally:
        db.close()


def create_audit_log(session_id: str, action: str, outcome: str, details: Optional[Dict[str, Any]] = None, customer_id: Optional[str] = None, database_path=None) -> str:
    log_id = "LOG-" + uuid.uuid4().hex
    details_json = json.dumps(details or {}, sort_keys=True)
    db = connect(database_path)
    try:
        with db:
            if customer_id is not None and not db.execute("SELECT 1 FROM customers WHERE customer_id = ?", (customer_id,)).fetchone():
                raise ValueError("Unknown customer_id")
            db.execute("INSERT INTO audit_logs VALUES (?, ?, ?, ?, ?, ?, datetime('now'))", (log_id, _required(session_id, "session_id"), customer_id, _required(action, "action"), _required(outcome, "outcome"), details_json))
        return log_id
    finally:
        db.close()
