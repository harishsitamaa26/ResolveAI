"""Show SQLite-backed conversation memory and connection-restart restoration."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.demo_models import MockSupportLLM
from config.settings import settings
from database.repository import get_customer
from database.seed_data import seed_database
from memory.application import PersistentMemoryApplication


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--customer-id", default="CUST0001", help="Trusted fictional demo identity")
    parser.add_argument("--live", action="store_true", help="Use paid OpenRouter requests instead of the deterministic mock")
    args = parser.parse_args()
    seed_database()
    if not get_customer(args.customer_id):
        parser.error("Choose a seeded fictional customer such as CUST0001")

    llm_service = MockSupportLLM()
    if args.live:
        settings.validate()
        from services import llm_service as configured_llm
        llm_service = configured_llm
        print("Mode: LIVE OpenRouter; this demo makes paid model requests.")
    else:
        print("Mode: deterministic mock; no API requests.")

    with PersistentMemoryApplication(llm_service=llm_service) as application:
        session = application.create_conversation(args.customer_id)
        print(f"Created session {session.session_id} for trusted demo customer {args.customer_id}.")
        first = application.invoke(session.session_id, args.customer_id,
                                   "My order ID is ORD1001. Where is my laptop?", turn_id="memory-demo-first-turn")
        print(f"First turn: {first.final_response}")
        print("Closing the app and checkpoint connection to simulate an application restart.")

    with PersistentMemoryApplication(llm_service=llm_service) as restarted:
        restored = restarted.get_conversation(session.session_id, args.customer_id)
        print(f"Restored session with the same thread: {restored.thread_id == session.thread_id}.")
        print("Sanitized restored conversation:")
        for message in restarted.get_messages(session.session_id, args.customer_id):
            print(f"  {message['role']}: {message['content']}")
        followup = restarted.invoke(session.session_id, args.customer_id,
                                    "Can I get a refund for it?", turn_id="memory-demo-followup")
        print(f"Follow-up classification: {followup.complaint_type}")
        print(f"Follow-up tools: {', '.join(item.get('tool_name', '') for item in followup.tool_execution_summary)}")
        print(f"Follow-up case status: {followup.case_status}")
        print(f"Follow-up response: {followup.final_response}")
        print(f"Sanitized state summary: {restarted.get_state_summary(session.session_id, args.customer_id)}")

        separate = restarted.create_conversation(args.customer_id)
        print(f"Separate conversation starts with {restarted.get_state_summary(separate.session_id, args.customer_id)['message_count']} messages.")
        try:
            restarted.get_by_thread(session.thread_id, "CUST0002")
        except PermissionError:
            print("Cross-customer thread lookup: blocked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
