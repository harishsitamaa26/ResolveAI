"""Send one fictional, mock-model workflow and verify Cloud ingestion."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from agents.demo_models import MockSupportLLM
from config.settings import settings
from database.seed_data import seed_database
from memory.application import PersistentMemoryApplication
from scripts.verify_langfuse import configured_client, observations
from services import observability as obs


def run_demo(sdk):
    with TemporaryDirectory() as folder:
        config = replace(settings, database_path=str(Path(folder) / "demo.db"),
                         checkpoint_path=str(Path(folder) / "checkpoint.db"), memory_enabled=True)
        seed_database(config.database_path)
        with PersistentMemoryApplication(llm_service=MockSupportLLM(), configuration=config) as app:
            session = app.create_conversation("CUST0001", order_id="ORD1001")
            with sdk.start_as_current_span(name="ResolveAI.demo") as span:
                result = app.invoke(session.session_id, "CUST0001", "Where is order ORD1001?")
                print("Fictional workflow:", result.case_status)
                return span.trace_id


def main():
    sdk = configured_client()
    if sdk is None:
        return 1
    try:
        trace_id = run_demo(sdk)
        print("Demo trace:", sdk.get_trace_url(trace_id=trace_id) or trace_id, flush=True)
        print("Recheck after indexing: python -m scripts.verify_langfuse --trace-id", trace_id, flush=True)
        obs.flush()
        for delay in (2, 5, 10, 15, 30, 60, 90, 90):
            print(f"Waiting for Cloud indexing. Next check in {delay} seconds.", flush=True)
            sleep(delay)
            rows = observations(trace_id)
            names = {row["name"] for row in rows if row["traceId"] == trace_id}
            if {"ResolveAI", "get_order_status", "track_shipment", "finalize_response"} <= names:
                print("Cloud ingestion verified. Both tools and workflow completion are visible.")
                return 0
        print("Cloud ingestion unconfirmed. Check the link again after indexing.")
        return 1
    except Exception as exc:
        print("Demo or Cloud lookup failed:", type(exc).__name__)
        return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        obs.shutdown()
