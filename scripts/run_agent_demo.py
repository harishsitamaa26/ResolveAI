"""Interactive fictional customer support demo (mock by default; --live is paid)."""
import argparse
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agents.demo_models import MockSupportLLM
from agents.support_agent import build_support_agent
from config.settings import settings
from database.repository import get_customer
from database.seed_data import seed_database
from tools.schemas import ToolContext


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--customer-id", default="CUST0001", help="Fictional seeded customer ID")
    parser.add_argument("--complaint", help="Complaint text; otherwise an interactive prompt is shown")
    parser.add_argument("--live", action="store_true", help="Use paid OpenRouter model calls instead of the deterministic mock")
    args = parser.parse_args()

    seed_database()
    customer = get_customer(args.customer_id)
    if not customer:
        parser.error("Choose a seeded fictional customer, such as CUST0001.")
    complaint = args.complaint if args.complaint is not None else input("Customer complaint: ")
    run_id = uuid.uuid4().hex[:12]
    session_id = f"demo-session-{run_id}"
    case_id = f"demo-case-{run_id}"
    context = ToolContext(customer_id=customer["customer_id"], session_id=session_id,
                          case_id=case_id, database_path=settings.database_path)
    llm = None
    if args.live:
        settings.validate()
        from services import llm_service
        llm = llm_service
        print("Mode: LIVE OpenRouter (paid requests)")
    else:
        llm = MockSupportLLM()
        print("Mode: deterministic mock (no API requests)")

    output = build_support_agent(context, llm_service=llm).invoke(complaint)
    print(f"\nClassification: {output.complaint_type} | sentiment={output.sentiment} | urgency={output.urgency}")
    print("Tool execution outcomes:")
    for event in output.execution_events:
        if event.get("node") != "execute_tools":
            continue
        args_text = json.dumps(event.get("arguments", {}), sort_keys=True)
        print(f"  {event.get('tool_name')}: args={args_text}; success={event.get('success')}; error={event.get('error_code')}")
    print("Graph node transitions:")
    for event in output.execution_events:
        if event.get("node") != "execute_tools":
            print(f"  {event.get('node')}: {event.get('outcome', event.get('case_status', 'completed'))}")
    print(f"Case status: {output.case_status}")
    print(f"Requires human review: {output.requires_human_review}")
    if output.ticket_id:
        print(f"Ticket ID: {output.ticket_id}")
    if output.error:
        print(f"Error: {output.error['code']} — {output.error['message']}")
    print(f"Response: {output.final_response}")
    return 0 if output.case_status != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
