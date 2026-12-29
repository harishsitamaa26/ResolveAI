"""Customer owned order lookup."""
from database.repository import get_customer_order
from tools._common import failure, guarded, result, safe_tool
from tools.schemas import OrderArgs


def build_order_tools(context):
    @guarded("get_order_status")
    def lookup(order_id: str):
        order_id = context.require_order(order_id)
        row = get_customer_order(context.customer_id, order_id, context.database_path)
        if row is None:
            return failure("get_order_status", "NOT_FOUND_OR_ACCESS_DENIED", "Order was not found for the current customer.")
        fields = ("order_id", "product_name", "quantity", "order_status", "payment_status", "order_date", "delivered_at", "amount_cents", "currency")
        return result("get_order_status", {k: row[k] for k in fields})
    return [safe_tool("get_order_status", args_schema=OrderArgs, description="Look up an order owned by the current customer, including item, status, payment and integer-cent amount details.")(lookup)]
