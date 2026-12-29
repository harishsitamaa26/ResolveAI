"""Read-only lookup of configured company policy rules."""
import json
from pathlib import Path
from tools._common import failure, result, guarded, safe_tool
from tools.schemas import PolicyArgs

POLICY_MAP = {"refund": "refund_eligibility", "replacement": "product_replacement", "cancellation": "order_cancellation", "delivery_delay": "late_delivery", "lost_shipment": "lost_shipment", "compensation": "compensation", "fraud": "fraud_and_sensitive_complaints", "escalation": "human_escalation"}


def build_policy_tools(context=None):
    @guarded("search_company_policy")
    def search(category: str):
        if context and context.guest and category not in {
                "refund", "replacement", "cancellation", "delivery_delay", "lost_shipment"}:
            return failure("search_company_policy", "UNKNOWN_POLICY_CATEGORY", "Choose a public support policy.")
        if category not in POLICY_MAP:
            return failure("search_company_policy", "UNKNOWN_POLICY_CATEGORY", "The requested policy category is not recognized.")
        path = Path(__file__).resolve().parents[1] / "data" / "company_policies.json"
        policy = json.loads(path.read_text(encoding="utf-8"))
        return result("search_company_policy", {"category": category, "policy_version": policy["policy_version"], "rules": policy[POLICY_MAP[category]]})
    return [safe_tool("search_company_policy", args_schema=PolicyArgs, description="Read the configured company policy for refund, replacement, cancellation, delivery delay, lost shipment, compensation, fraud or escalation. Policies are read-only.")(search)]
