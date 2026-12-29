"""Validated support ticket create, read and restricted updates."""
import hashlib
from database.repository import create_support_ticket, get_support_ticket, update_ticket_status
from tools._common import failure, guarded, result, safe_tool
from tools.schemas import TicketCreateArgs, TicketIdArgs, TicketUpdateArgs


def _keys(context):
    stable = f"{context.customer_id}:{context.case_id}".encode()
    digest = hashlib.sha256(stable).hexdigest()[:20]
    return f"T-{digest}", f"case-{digest}"


def build_ticket_tools(context):
    @guarded("create_support_ticket")
    def create(order_id=None, complaint_category="other", description="", priority="normal", sentiment="neutral"):
        order_id = context.require_order(order_id)
        ticket_id, key = _keys(context)
        row = create_support_ticket({"ticket_id": ticket_id, "customer_id": context.customer_id, "order_id": order_id,
            "complaint_type": complaint_category, "description": description, "priority": priority,
            "sentiment": sentiment, "ticket_status": "open", "idempotency_key": key}, context.database_path)
        return result("create_support_ticket", {"ticket_id": row["ticket_id"], "ticket_status": row["ticket_status"]}, "Ticket created or existing case ticket returned.")

    @guarded("get_support_ticket")
    def get(ticket_id: str):
        row = get_support_ticket(context.customer_id, ticket_id, context.database_path)
        if row is None or (context.order_id and row["order_id"] != context.order_id):
            return failure("get_support_ticket", "NOT_FOUND_OR_ACCESS_DENIED", "Ticket was not found for the current customer.")
        fields = ("ticket_id", "order_id", "complaint_type", "description", "priority", "sentiment", "ticket_status", "resolution", "escalation_reason", "created_at", "updated_at")
        if context.order_id:
            fields = ("ticket_id", "order_id", "ticket_status", "priority", "updated_at")
        return result("get_support_ticket", {k: row[k] for k in fields})

    @guarded("update_support_ticket")
    def update(ticket_id: str, ticket_status: str, resolution=None):
        if context.order_id and ticket_id != _keys(context)[0]:
            raise PermissionError
        if ticket_status in {"resolved", "closed"}:
            return failure("update_support_ticket", "POLICY_RESTRICTED", "Only a human reviewer may resolve or close a ticket.", requires_human_review=True)
        changed = update_ticket_status(context.customer_id, ticket_id, ticket_status, database_path=context.database_path, order_id=context.order_id)
        if not changed:
            return failure("update_support_ticket", "NOT_FOUND_OR_ACCESS_DENIED", "Ticket was not found for the current customer.")
        row = get_support_ticket(context.customer_id, ticket_id, context.database_path)
        return result("update_support_ticket", {"ticket_id": ticket_id, "ticket_status": row["ticket_status"]})

    return [
        safe_tool("create_support_ticket", args_schema=TicketCreateArgs, description="Create or return the idempotent support ticket for the trusted current case. The order, if supplied, must belong to the current customer.")(create),
        safe_tool("get_support_ticket", args_schema=TicketIdArgs, description="Read a support ticket only when it belongs to the current customer.")(get),
        safe_tool("update_support_ticket", args_schema=TicketUpdateArgs, description="Move an owned ticket through permitted non-final statuses. The agent cannot resolve or close tickets or change protected approval fields.")(update),
    ]
