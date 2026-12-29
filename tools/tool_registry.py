"""Reusable registry of explicitly approved tools bound to trusted identity."""
from tools.schemas import ToolContext
from tools.customer_tools import build_customer_tools
from tools.order_tools import build_order_tools
from tools.shipment_tools import build_shipment_tools
from tools.policy_tools import build_policy_tools
from tools.eligibility_tools import build_eligibility_tools
from tools.ticket_tools import build_ticket_tools
from tools.escalation_tools import build_escalation_tools

READ_ONLY_NAMES = frozenset({"get_customer_details", "get_customer_history", "get_order_status", "track_shipment", "search_company_policy", "check_refund_eligibility", "check_replacement_eligibility", "get_support_ticket"})
WRITE_NAMES = frozenset({"create_support_ticket", "update_support_ticket", "escalate_to_human"})


def _all(context):
    trusted = context if isinstance(context, ToolContext) else ToolContext.model_validate(context)
    if trusted.guest:
        return build_policy_tools(trusted)
    profile = [] if trusted.order_id else build_customer_tools(trusted)
    return (profile + build_order_tools(trusted) + build_shipment_tools(trusted)
            + build_policy_tools(trusted) + build_eligibility_tools(trusted) + build_ticket_tools(trusted)
            + build_escalation_tools(trusted))


def get_read_only_tools(context):
    """Return approved lookup and deterministic eligibility tools."""
    return [t for t in _all(context) if t.name in READ_ONLY_NAMES]


def get_write_tools(context):
    """Return explicitly permitted ticket writes; no financial action tools."""
    return [t for t in _all(context) if t.name in WRITE_NAMES]


def get_approved_tools(context):
    """Return all approved tools for future LangGraph binding."""
    return _all(context)
