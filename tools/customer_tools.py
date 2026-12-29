"""Customer scoped profile and bounded support history tools."""
from database.repository import get_customer, get_customer_ticket_history
from tools._common import failure, guarded, result, safe_tool
from tools.schemas import EmptyArgs


def build_customer_tools(context):
    @guarded("get_customer_details")
    def details():
        row = get_customer(context.customer_id, context.database_path)
        if row is None:
            return failure("get_customer_details", "NOT_FOUND", "Customer record was not found.")
        # Deliberately omit email and phone from the agent-facing view.
        return result("get_customer_details", {k: row[k] for k in ("customer_id", "name", "account_status")})

    @guarded("get_customer_history")
    def history():
        rows = get_customer_ticket_history(context.customer_id, context.database_path)[-10:]
        safe = [{k: row.get(k) for k in ("ticket_id", "order_id", "complaint_type", "ticket_status", "created_at")} for row in rows]
        return result("get_customer_history", {"tickets": safe, "limit": 10})

    return [
        safe_tool("get_customer_details", args_schema=EmptyArgs, description="Get the current authenticated customer's minimal profile. No customer ID is accepted.")(details),
        safe_tool("get_customer_history", args_schema=EmptyArgs, description="Get up to ten recent support tickets for the current authenticated customer. No customer ID is accepted.")(history),
    ]
