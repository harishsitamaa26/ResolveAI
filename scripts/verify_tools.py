"""Offline verification of registered ResolveAI tools using a temporary database."""
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database.seed_data import seed_database
from tools.schemas import ToolContext
from tools.tool_registry import get_approved_tools


def main():
    with tempfile.TemporaryDirectory(prefix="resolveai-tools-") as directory:
        path = Path(directory) / "demo.db"
        seed_database(path)
        ctx = ToolContext(customer_id="CUST0001", session_id="verify-session", case_id="verify-case", database_path=str(path))
        tools = {item.name: item for item in get_approved_tools(ctx)}
        cases = [
            ("get_order_status", {"order_id": "ORD1001"}),
            ("get_order_status", {"order_id": "NO-SUCH-ORDER"}),
            ("get_order_status", {"order_id": "ORD1002"}),
            ("track_shipment", {"order_id": "ORD1001"}),
            ("search_company_policy", {"category": "refund"}),
            ("check_refund_eligibility", {"order_id": "ORD1001"}),
            ("check_replacement_eligibility", {"order_id": "ORD1001", "complaint_category": "damaged_product"}),
            ("create_support_ticket", {"order_id": "ORD1001", "complaint_category": "late_delivery", "description": "Fictional demo request"}),
            ("create_support_ticket", {"order_id": "ORD1001", "complaint_category": "late_delivery", "description": "Retry"}),
            ("escalate_to_human", {"order_id": "ORD1001", "reason": "Verification escalation"}),
        ]
        for name, args in cases:
            output = tools[name].invoke(args)
            print(f"{name}: {'PASS' if output['success'] or output['error_code'] else 'FAIL'} — {output['message']}")
            if not output.get("success") and name not in {"get_order_status"}:
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
