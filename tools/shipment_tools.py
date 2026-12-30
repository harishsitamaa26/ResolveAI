"""Customer owned shipment lookup."""
from datetime import date
from database.repository import get_customer_order, get_shipment
from services.delivery_rules import tracking_summary
from tools._common import failure, guarded, result, safe_tool
from tools.schemas import OrderArgs


def build_shipment_tools(context):
    @guarded("track_shipment")
    def track(order_id: str):
        order_id = context.require_order(order_id)
        row = get_shipment(context.customer_id, order_id, context.database_path)
        order = get_customer_order(context.customer_id, order_id, context.database_path)
        if row is None or order is None:
            return failure("track_shipment", "NOT_FOUND_OR_ACCESS_DENIED", "Shipment was not found for the current customer.")
        fields = ("carrier", "tracking_number", "shipment_status", "estimated_delivery", "actual_delivery")
        data = {k: row[k] for k in fields}
        data["delivery_summary"] = tracking_summary(order, row, date.today(), context=context)
        return result("track_shipment", data)
    return [safe_tool("track_shipment", args_schema=OrderArgs, description="Track a shipment for an order owned by the current customer.")(track)]
