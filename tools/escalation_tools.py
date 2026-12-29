"""Persist human review escalations on an idempotent support ticket."""
from database.repository import create_support_ticket, get_support_ticket, update_ticket_status
from tools._common import failure, guarded, result, safe_tool
from tools.schemas import EscalationArgs
from tools.ticket_tools import _keys


def build_escalation_tools(context):
    @guarded("escalate_to_human")
    def escalate(reason: str, priority: str = "high", order_id=None):
        order_id = context.require_order(order_id)
        ticket_id, key = _keys(context)
        row = create_support_ticket({"ticket_id": ticket_id, "customer_id": context.customer_id, "order_id": order_id,
            "complaint_type": "human_escalation", "description": reason, "priority": priority,
            "sentiment": "negative", "ticket_status": "open", "idempotency_key": key}, context.database_path)
        if row["ticket_status"] != "escalated":
            update_ticket_status(context.customer_id, row["ticket_id"], "escalated", escalation_reason=reason, database_path=context.database_path)
        current = get_support_ticket(context.customer_id, row["ticket_id"], context.database_path)
        return result("escalate_to_human", {"ticket_id": current["ticket_id"], "escalation_status": current["ticket_status"], "reason": current["escalation_reason"] or reason}, "Human review escalation recorded.", requires_human_review=True)
    return [safe_tool("escalate_to_human", args_schema=EscalationArgs, description="Persist an idempotent human review escalation on the current case ticket, with a reason and priority.")(escalate)]
