"""Deterministic policy and order based eligibility checks; never execute actions."""
import json
from datetime import date
from pathlib import Path
from database.repository import get_customer_order, get_refundable_balance, get_shipment
from tools._common import failure, guarded, result, safe_tool
from tools.schemas import OrderArgs, ReplacementEligibilityArgs


def _policy():
    return json.loads((Path(__file__).resolve().parents[1] / "data/company_policies.json").read_text(encoding="utf-8"))


def _no_refundable_balance(order_id, *, completed):
    reason = (f"Order {order_id} has already been fully refunded in this simulation."
              if completed else
              f"An existing refund request covers the remaining balance for order {order_id}.")
    return result("check_refund_eligibility", {
        "eligible": False, "eligible_amount_cents": 0, "requires_human_review": False,
        "refund_state": "fully_refunded" if completed else "already_requested",
        "reason": reason + " No new ticket is needed.",
    })


def build_eligibility_tools(context):
    @guarded("check_refund_eligibility")
    def refund(order_id: str):
        order_id = context.require_order(order_id)
        order = get_customer_order(context.customer_id, order_id, context.database_path)
        if order is None:
            return failure("check_refund_eligibility", "NOT_FOUND_OR_ACCESS_DENIED", "Order was not found for the current customer.")
        if order["payment_status"] == "refunded":
            return _no_refundable_balance(order_id, completed=True)
        policy = _policy()["refund_eligibility"]
        common = {"eligible_amount_cents": 0, "requires_human_review": True}
        if order["payment_status"] not in {"paid", "partially_refunded"}:
            return result("check_refund_eligibility", {**common, "eligible": False, "reason": "Order payment is not in paid status."}, requires_human_review=True)
        if order["order_status"] not in ("delivered", "returned"):
            return result("check_refund_eligibility", {**common, "eligible": False, "reason": "Policy requires a delivered or returned order."}, requires_human_review=True)
        if not order["delivered_at"]:
            return result("check_refund_eligibility", {**common, "eligible": False, "reason": "Delivery date is unavailable; request information or human review."}, requires_human_review=True)
        try:
            age = (date.today() - date.fromisoformat(order["delivered_at"][:10])).days
        except (ValueError, TypeError):
            return result("check_refund_eligibility", {**common, "eligible": False, "reason": "Delivery date cannot be verified."}, requires_human_review=True)
        eligible = 0 <= age <= int(policy["window_days_from_delivery"])
        balance = get_refundable_balance(context.customer_id, order_id, context.database_path)
        if balance and balance["eligible_amount_cents"] == 0 and balance["order_amount_cents"] > 0:
            return _no_refundable_balance(
                order_id, completed=balance["simulated_amount_cents"] >= balance["order_amount_cents"])
        eligible_amount = min(int(order["amount_cents"]), balance["eligible_amount_cents"]) if eligible and balance else 0
        eligible = eligible and eligible_amount > 0
        return result("check_refund_eligibility", {"eligible": eligible, "reason": "Within configured delivery window." if eligible else "Outside policy window or no refundable balance remains.", "eligible_amount_cents": eligible_amount, "currency": order["currency"], "refunded_amount_cents": balance["refunded_amount_cents"] if balance else 0, "requires_human_review": True}, requires_human_review=True)

    @guarded("check_replacement_eligibility")
    def replacement(order_id: str, complaint_category: str):
        order_id = context.require_order(order_id)
        order = get_customer_order(context.customer_id, order_id, context.database_path)
        if order is None:
            return failure("check_replacement_eligibility", "NOT_FOUND_OR_ACCESS_DENIED", "Order was not found for the current customer.")
        shipment = get_shipment(context.customer_id, order_id, context.database_path)
        policy = _policy()["product_replacement"]
        if not shipment or not shipment["actual_delivery"]:
            return result("check_replacement_eligibility", {"eligible": False, "reason": "Verified delivery information is unavailable.", "approval_required": True}, requires_human_review=True)
        try:
            age = (date.today() - date.fromisoformat(shipment["actual_delivery"][:10])).days
        except (ValueError, TypeError):
            age = -1
        eligible_category = complaint_category.strip().lower() in {"damaged_product", "missing_item", "defective_product"}
        eligible = eligible_category and 0 <= age <= int(policy["damaged_reporting_window_days_from_delivery"])
        reason = "Issue and delivery are within the configured replacement window." if eligible else "Issue does not meet the configured replacement criteria or window."
        return result("check_replacement_eligibility", {"eligible": eligible, "reason": reason, "approval_required": bool(policy["approval_required"])}, requires_human_review=bool(policy["approval_required"]))

    return [
        safe_tool("check_refund_eligibility", args_schema=OrderArgs, description="Deterministically check refund policy, verified ownership, payment and delivery status. This never executes a refund.")(refund),
        safe_tool("check_replacement_eligibility", args_schema=ReplacementEligibilityArgs, description="Check replacement policy against verified order and delivery data. This never creates a replacement.")(replacement),
    ]
