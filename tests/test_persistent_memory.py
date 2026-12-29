import json
import re
import sqlite3

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agents.schemas import ComplaintTriage
from agents.nodes import _bounded_messages
from config.settings import Settings
from database.seed_data import seed_database
from memory.application import MemoryDisabledError, PendingReviewError, PersistentMemoryApplication
from tools.schemas import ToolContext
from tools.tool_registry import get_approved_tools
from agents.demo_models import MockSupportLLM


class ConversationMock:
    """Mock uses saved customer conversation and fresh tool results on every turn."""
    def __init__(self):
        self.triage_order_ids = []

    def classify_complaint(self, messages, schema):
        current = str(messages[-1].content)
        history = " ".join(str(message.content) for message in messages if isinstance(getattr(message, "content", None), str))
        lowered = current.lower()
        kind = "refund_request" if "refund" in lowered else ("delivery_delay" if "where" in lowered or "shipment" in lowered else "general_inquiry")
        order = re.search(r"\bORD\d+\b", current, re.IGNORECASE)
        if order is None and kind in {"refund_request", "delivery_delay", "lost_shipment"}:
            order = re.search(r"\bORD\d+\b", history, re.IGNORECASE)
        self.triage_order_ids.append(order.group(0).upper() if order else None)
        return ComplaintTriage(complaint_type=kind, sentiment="neutral", urgency="normal",
                               order_id=order.group(0).upper() if order else None,
                               missing_information=["order_id"] if kind == "refund_request" and not order else [])

    def invoke_agent(self, messages, tools):
        last_human = max(index for index, message in enumerate(messages) if getattr(message, "type", None) == "human")
        current_text = str(messages[last_human].content).lower()
        current_tool_messages = [message for message in messages[last_human + 1:] if getattr(message, "type", None) == "tool"]
        if not current_tool_messages:
            if "refund" not in current_text and not any(term in current_text for term in ("where", "shipment", "delivery", "order")):
                return AIMessage(content="I can help with that general question.")
            name = "check_refund_eligibility" if "refund" in current_text else "get_order_status"
            order = re.search(r"\bORD\d+\b", " ".join(str(message.content) for message in messages), re.IGNORECASE)
            args = {"order_id": order.group(0).upper()} if order else {"order_id": "ORD1001"}
            return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"turn-{len(messages)}", "type": "tool_call"}])
        last = current_tool_messages[-1]
        result = json.loads(last.content)
        if last.name == "get_order_status" and result.get("success"):
            return AIMessage(content="", tool_calls=[{"name": "track_shipment", "args": {"order_id": result["data"]["order_id"]}, "id": "follow-shipment", "type": "tool_call"}])
        if last.name == "track_shipment" and result.get("success"):
            return AIMessage(content=f"The saved order {result['data']['tracking_number']} is currently {result['data']['shipment_status']}.")
        return AIMessage(content="I checked the current eligibility information and referred this request for human review.")


def configuration(tmp_path, *, enabled=True):
    return Settings(openrouter_api_key="mock", openrouter_base_url="https://example.invalid/v1",
                    primary_model="test-model", fallback_model=None,
                    database_path=str(tmp_path / "business.db"), checkpoint_path=str(tmp_path / "memory" / "checkpoints.db"),
                    memory_enabled=enabled, max_conversation_messages=40)


def test_memory_disabled_fails_explicitly(tmp_path):
    with pytest.raises(MemoryDisabledError):
        PersistentMemoryApplication(llm_service=ConversationMock(), configuration=configuration(tmp_path, enabled=False))


def test_persistent_multi_turn_survives_connection_restart_and_isolated(tmp_path):
    config = configuration(tmp_path)
    seed_database(config.database_path)
    service = ConversationMock()
    with PersistentMemoryApplication(llm_service=service, configuration=config) as first_app:
        session = first_app.create_conversation("CUST0001")
        first = first_app.invoke(session.session_id, "CUST0001", "My order ID is ORD1001. Where is my laptop?", turn_id="turn-one")
        assert first.case_status == "resolved"
        assert [x["tool_name"] for x in first.tool_execution_summary] == ["get_order_status", "track_shipment"]
        summary = first_app.get_state_summary(session.session_id, "CUST0001")
        assert summary["case_status"] == "resolved"
        assert first_app.get_checkpoint_history(session.session_id, "CUST0001")
        assert len(first_app.get_messages(session.session_id, "CUST0001")) == 2

    # The first application and both of its SQLite connections have been closed.
    with PersistentMemoryApplication(llm_service=service, configuration=config) as restarted:
        restored = restarted.get_conversation(session.session_id, "CUST0001")
        assert restored.thread_id == session.thread_id
        assert len(restarted.get_messages(session.session_id, "CUST0001")) == 2
        followup = restarted.invoke(session.session_id, "CUST0001", "Can I get a refund for it?", turn_id="turn-two")
        assert service.triage_order_ids[-1] == "ORD1001"
        assert followup.complaint_type == "refund_request"
        assert followup.tool_execution_summary[0]["tool_name"] == "check_refund_eligibility"
        assert followup.case_status == "escalated"
        assert followup.ticket_id
        assert restarted.get_ticket_references(session.session_id, "CUST0001") == [followup.ticket_id]
        assert len(restarted.get_messages(session.session_id, "CUST0001")) == 4
        assert restarted.get_case_status(session.session_id, "CUST0001") == "escalated"
        with pytest.raises(PendingReviewError):
            restarted.invoke(session.session_id, "CUST0001", "Actually, check another thing")
        # An idempotent retry of the exact completed turn returns its saved result.
        retry = restarted.invoke(session.session_id, "CUST0001", "Can I get a refund for it?", turn_id="turn-two")
        assert retry.ticket_id == followup.ticket_id

        new_case = restarted.start_new_case(session.session_id, "CUST0001")
        assert new_case.case_id != session.case_id
        empty_case_summary = restarted.get_state_summary(session.session_id, "CUST0001")
        assert empty_case_summary["case_id"] == new_case.case_id
        assert empty_case_summary["case_status"] == "new"
        assert empty_case_summary["approval_required"] is False
        fresh = restarted.invoke(session.session_id, "CUST0001", "What are your support hours?", turn_id="new-case-turn")
        assert fresh.requires_human_review is False
        assert fresh.ticket_id is None
        summary = restarted.get_state_summary(session.session_id, "CUST0001")
        assert summary["tool_execution_count"] == 0
        assert summary["retry_count"] == 0
        assert summary["approval_required"] is False

        second = restarted.create_conversation("CUST0001")
        assert restarted.get_state_summary(second.session_id, "CUST0001")["message_count"] == 0
        with pytest.raises(PermissionError):
            restarted.get_state_summary(session.session_id, "CUST0002")
        with pytest.raises(PermissionError):
            restarted.get_by_thread(session.thread_id, "CUST0002")


def test_same_turn_id_does_not_append_duplicate_messages(tmp_path):
    config = configuration(tmp_path)
    seed_database(config.database_path)
    service = ConversationMock()
    with PersistentMemoryApplication(llm_service=service, configuration=config) as app:
        session = app.create_conversation("CUST0001")
        first = app.invoke(session.session_id, "CUST0001", "Where is ORD1001?", turn_id="stable-turn")
        repeated = app.invoke(session.session_id, "CUST0001", "Where is ORD1001?", turn_id="stable-turn")
        assert repeated.final_response == first.final_response
        assert len(app.get_messages(session.session_id, "CUST0001")) == 2


def test_mock_ui_fault_scenario_retries_actual_tool_and_live_blocks_simulation(tmp_path):
    config = configuration(tmp_path)
    seed_database(config.database_path)
    with PersistentMemoryApplication(llm_service=MockSupportLLM(), configuration=config,
                                     enable_mock_fault_simulation=True) as app:
        session = app.create_conversation("CUST0008")
        result = app.invoke(session.session_id, "CUST0008", "Where is my order ORD1008?",
                            turn_id="mock-fault-turn", simulate_transient_tool_failure=True)
        summary = app.get_execution_summary(session.session_id, "CUST0008")
        assert result.case_status == "resolved"
        assert summary["total_tool_attempts"] >= 3  # one injected temporary failure, retry, then shipment lookup
        assert summary["retry_count"] >= 1
        assert any(event.get("event") == "retry_scheduled" for event in summary["recovery_events"])
        assert any(event.get("event") == "demo_fault_injected" for event in summary["recovery_events"])
    with PersistentMemoryApplication(llm_service=MockSupportLLM(), configuration=config) as live_app:
        session = live_app.create_conversation("CUST0008")
        with pytest.raises(PermissionError):
            live_app.invoke(session.session_id, "CUST0008", "Where is my order ORD1008?",
                            simulate_transient_tool_failure=True)


def test_mock_agent_uses_seeded_order_delayed_missing_and_ownership_scenarios(tmp_path):
    config = configuration(tmp_path)
    seed_database(config.database_path)
    with PersistentMemoryApplication(llm_service=MockSupportLLM(), configuration=config) as app:
        order_session = app.create_conversation("CUST0001")
        order_result = app.invoke(order_session.session_id, "CUST0001", "Where is my order ORD1001?",
                                  turn_id="seeded-order-status")
        assert order_result.case_status == "resolved"
        assert [item["tool_name"] for item in order_result.tool_execution_summary] == ["get_order_status", "track_shipment"]

        delayed_session = app.create_conversation("CUST0006")
        delayed_result = app.invoke(delayed_session.session_id, "CUST0006",
                                    "My delivery for order ORD1006 is delayed. Can you investigate?",
                                    turn_id="seeded-delayed-shipment")
        assert delayed_result.case_status == "escalated"
        assert [item["tool_name"] for item in delayed_result.tool_execution_summary] == [
            "get_order_status", "track_shipment", "escalate_to_human"]

        missing_session = app.create_conversation("CUST0001")
        missing_result = app.invoke(missing_session.session_id, "CUST0001", "Where is my order?",
                                    turn_id="seeded-missing-order")
        assert missing_result.case_status == "awaiting_customer"
        assert missing_result.tool_execution_summary == []

        unauthorized_session = app.create_conversation("CUST0001")
        unauthorized_result = app.invoke(unauthorized_session.session_id, "CUST0001",
                                         "Please look up order ORD1002.", turn_id="seeded-unauthorized-order")
        assert unauthorized_result.case_status == "awaiting_customer"
        assert unauthorized_result.tool_execution_summary[0]["error_code"] == "NOT_FOUND_OR_ACCESS_DENIED"


def test_context_limit_trims_old_messages_without_breaking_tool_pairs():
    messages = []
    for index in range(12):
        messages.append(HumanMessage(content=f"Question {index}", id=f"human-{index}"))
        messages.append(AIMessage(content="", tool_calls=[{"name": "get_order_status", "args": {"order_id": "ORD1001"}, "id": f"call-{index}", "type": "tool_call"}]))
        messages.append(ToolMessage(content="{}", tool_call_id=f"call-{index}", name="get_order_status"))
    selected = _bounded_messages(messages, 16)
    assert len(selected) <= 16
    for index, message in enumerate(selected):
        if getattr(message, "tool_calls", None):
            tool_id = message.tool_calls[0]["id"]
            assert index + 1 < len(selected)
            assert isinstance(selected[index + 1], ToolMessage)
            assert selected[index + 1].tool_call_id == tool_id


def test_ambiguous_order_reference_asks_for_clarification(tmp_path):
    config = configuration(tmp_path)
    seed_database(config.database_path)
    with PersistentMemoryApplication(llm_service=ConversationMock(), configuration=config) as app:
        session = app.create_conversation("CUST0001")
        output = app.invoke(session.session_id, "CUST0001",
                            "Where are ORD1001 and ORD1002?", turn_id="ambiguous-orders")
        assert output.case_status == "awaiting_customer"
        assert output.tool_execution_summary == []
        assert "Which order" in output.final_response


def test_replaying_ticket_tool_after_post_write_crash_is_idempotent(tmp_path, monkeypatch):
    path = tmp_path / "business.db"
    seed_database(path)
    config = configuration(tmp_path)

    class TicketMock:
        def classify_complaint(self, messages, schema):
            return ComplaintTriage(complaint_type="general_inquiry", sentiment="neutral", urgency="normal")

        def invoke_agent(self, messages, tools):
            if any(getattr(message, "type", None) == "tool" for message in messages):
                return AIMessage(content="I opened your support ticket and can confirm it is recorded.")
            return AIMessage(content="", tool_calls=[{"name": "create_support_ticket", "args": {"order_id": "ORD1001", "complaint_category": "other", "description": "Persistent replay check"}, "id": "ticket-write", "type": "tool_call"}])

    class SimulatedCrash(BaseException):
        pass

    original_get_tools = __import__("agents.nodes", fromlist=["get_approved_tools"]).get_approved_tools
    injected = {"done": False}

    class CrashAfterWrite:
        name = "create_support_ticket"
        def __init__(self, original):
            self.original = original
        def invoke(self, args):
            result = self.original.invoke(args)
            if not injected["done"]:
                injected["done"] = True
                raise SimulatedCrash()
            return result

    def patched_tools(context):
        values = original_get_tools(context)
        return [CrashAfterWrite(item) if item.name == "create_support_ticket" else item for item in values]

    monkeypatch.setattr("agents.nodes.get_approved_tools", patched_tools)
    app = PersistentMemoryApplication(llm_service=TicketMock(), configuration=config)
    session = app.create_conversation("CUST0001")
    with pytest.raises(SimulatedCrash):
        app.invoke(session.session_id, "CUST0001", "Please open a ticket for ORD1001", turn_id="crash-turn")
    app.close()

    monkeypatch.setattr("agents.nodes.get_approved_tools", original_get_tools)
    with PersistentMemoryApplication(llm_service=TicketMock(), configuration=config) as restarted:
        recovered = restarted.resume_pending(session.session_id, "CUST0001")
        assert recovered.case_status == "resolved"
        assert recovered.ticket_id
        db = sqlite3.connect(path)
        try:
            count = db.execute("SELECT COUNT(*) FROM support_tickets WHERE idempotency_key LIKE 'case-%' AND description = ?", ("Persistent replay check",)).fetchone()[0]
        finally:
            db.close()
        assert count == 1


def test_order_lookup_does_not_ask_customer_for_tool_results(tmp_path):
    class LookupMock(ConversationMock):
        def classify_complaint(self, messages, schema):
            return ComplaintTriage(complaint_type="order_status", sentiment="neutral",
                                   urgency="normal", missing_information=[
                                       "current order status", "shipment details"])

    config = configuration(tmp_path)
    seed_database(config.database_path)
    with PersistentMemoryApplication(llm_service=LookupMock(), configuration=config) as app:
        session = app.create_conversation("CUST0001")
        result = app.invoke(session.session_id, "CUST0001", "Where is order ORD1001?")
        assert result.case_status == "resolved"
        assert [r["tool_name"] for r in result.tool_execution_summary] == [
            "get_order_status", "track_shipment"]

