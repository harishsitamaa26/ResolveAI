import json
import re

from langchain_core.messages import AIMessage

from agents.schemas import AgentConfig, ComplaintTriage
from agents.support_agent import build_support_agent
from database.seed_data import seed_database
from tools.schemas import ToolContext


class MultiStepService:
    """Mock that chooses shipment tracking only after observing a successful order result."""
    def __init__(self):
        self.calls = 0
        self.paired_tool_call_ids = []

    def classify_complaint(self, messages, schema):
        complaint = str(messages[-1].content)
        match = re.search(r"\bORD\d+\b", complaint, re.IGNORECASE)
        kind = "delivery_delay" if "where" in complaint.lower() or "delivery" in complaint.lower() else "general_inquiry"
        return ComplaintTriage(complaint_type=kind, sentiment="neutral", urgency="normal",
                               order_id=match.group(0).upper() if match else None)

    def invoke_agent(self, messages, tools):
        self.calls += 1
        observations = [message for message in messages if getattr(message, "type", "") == "tool"]
        if not observations:
            return AIMessage(content="", tool_calls=[{"name": "get_order_status", "args": {"order_id": "ORD1001"}, "id": "order-1", "type": "tool_call"}])
        last = observations[-1]
        self.paired_tool_call_ids.append(last.tool_call_id)
        data = json.loads(last.content)
        if last.name == "get_order_status" and data.get("success"):
            return AIMessage(content="", tool_calls=[{"name": "track_shipment", "args": {"order_id": data["data"]["order_id"]}, "id": "ship-2", "type": "tool_call"}])
        if last.name == "track_shipment" and data.get("success"):
            shipment = data["data"]
            return AIMessage(content=f"Your order is shipped. {shipment['carrier']} reports {shipment['shipment_status']} with estimated delivery {shipment['estimated_delivery']}.")
        return AIMessage(content="Your order is shipped. The verified carrier status is in transit.")


class SimpleService:
    def __init__(self, triage, responses):
        self.triage = triage
        self.responses = list(responses)

    def classify_complaint(self, messages, schema):
        return self.triage

    def invoke_agent(self, messages, tools):
        if len(self.responses) > 1:
            return self.responses.pop(0)
        return self.responses[0]


def make_agent(path, service, customer="CUST0001", case="case-a", **config):
    context = ToolContext(customer_id=customer, session_id=f"session-{case}", case_id=case, database_path=str(path))
    return build_support_agent(context, llm_service=service, config=AgentConfig(**config))


def test_graph_compiles_and_runs_dynamic_multiple_tool_iterations(tmp_path):
    path = tmp_path / "multi.db"
    seed_database(path)
    service = MultiStepService()
    agent = make_agent(path, service)
    assert agent.graph.get_graph().nodes
    output = agent.invoke("Where is order ORD1001?")
    assert output.case_status == "resolved"
    assert [item["tool_name"] for item in output.tool_execution_summary] == ["get_order_status", "track_shipment"]
    assert service.calls == 3
    assert service.paired_tool_call_ids == ["order-1", "ship-2"]
    assert "Courier" in output.final_response


def test_missing_order_information_asks_customer_without_tools(tmp_path):
    path = tmp_path / "missing.db"
    seed_database(path)
    triage = ComplaintTriage(complaint_type="order_status", sentiment="neutral", urgency="normal")
    output = make_agent(path, SimpleService(triage, [AIMessage(content="unused")])).invoke("Where is my order?")
    assert output.case_status == "awaiting_customer"
    assert output.tool_execution_summary == []
    assert "order_id" in output.final_response


def test_sensitive_case_is_persisted_for_human_review(tmp_path):
    path = tmp_path / "fraud.db"
    seed_database(path)
    triage = ComplaintTriage(complaint_type="fraud_sensitive", sentiment="very_negative", urgency="urgent")
    output = make_agent(path, SimpleService(triage, [AIMessage(content="unused")])).invoke("Someone used my account")
    assert output.case_status == "escalated"
    assert output.requires_human_review is True
    assert output.ticket_id
    assert output.tool_execution_summary == []


def test_angry_customer_is_not_automatically_fraud(tmp_path):
    path = tmp_path / "angry.db"
    seed_database(path)
    triage = ComplaintTriage(complaint_type="general_inquiry", sentiment="very_negative", urgency="high")
    output = make_agent(path, SimpleService(triage, [AIMessage(content="I understand this is frustrating. I can help with your question.")])).invoke("I am furious about your hours")
    assert output.case_status == "resolved"
    assert output.requires_human_review is False

    mislabeled = ComplaintTriage(complaint_type="fraud_sensitive", sentiment="very_negative", urgency="high")
    output = make_agent(path, SimpleService(mislabeled, [AIMessage(content="I understand this is frustrating.")]), case="case-angry-2").invoke("I am furious about your service")
    assert output.complaint_type == "unknown"
    assert output.case_status == "resolved"
    assert output.requires_human_review is False


def test_unknown_tool_is_rejected_and_financial_claim_forces_escalation(tmp_path):
    path = tmp_path / "restricted.db"
    seed_database(path)
    triage = ComplaintTriage(complaint_type="general_inquiry", sentiment="neutral", urgency="normal")
    bad_call = AIMessage(content="", tool_calls=[{"name": "execute_refund", "args": {"order_id": "ORD1001"}, "id": "bad-1", "type": "tool_call"}])
    response = AIMessage(content="Your refund has been processed.")
    output = make_agent(path, SimpleService(triage, [bad_call, response])).invoke("Please help")
    assert output.case_status == "escalated"
    assert output.tool_execution_summary[0]["error_code"] == "TOOL_NOT_ALLOWED"
    assert output.ticket_id


class RepeatingFailureService:
    def classify_complaint(self, messages, schema):
        return ComplaintTriage(complaint_type="general_inquiry", sentiment="neutral", urgency="normal")

    def invoke_agent(self, messages, tools):
        return AIMessage(content="", tool_calls=[{"name": "get_order_status", "args": {"order_id": "ORD1002"}, "id": f"repeat-{len(messages)}", "type": "tool_call"}])


def test_repeated_failed_tool_call_stops_and_reports_failure(tmp_path):
    path = tmp_path / "repeat.db"
    seed_database(path)
    output = make_agent(path, RepeatingFailureService()).invoke("Check this order")
    assert output.case_status == "failed"
    assert len(output.tool_execution_summary) == 2
    assert output.error["code"] == "REPEATED_FAILED_TOOL_CALL"


def test_tool_execution_limit_and_session_isolation(tmp_path):
    path = tmp_path / "limit.db"
    seed_database(path)
    output = make_agent(path, MultiStepService(), max_tool_executions=1).invoke("Where is order ORD1001?")
    assert output.case_status == "failed"
    assert output.error["code"] == "MAX_TOOL_EXECUTIONS"

    step_limited = make_agent(path, MultiStepService(), case="step-limit", max_agent_steps=1).invoke("Where is order ORD1001?")
    assert step_limited.case_status == "failed"
    assert step_limited.error["code"] == "MAX_AGENT_STEPS"

    # Same order ID under a different trusted customer resolves to an access-denied result.
    other_service = MultiStepService()
    other = make_agent(path, other_service, customer="CUST0002", case="case-b").invoke("Where is order ORD1001?")
    assert other.tool_execution_summary[0]["error_code"] == "NOT_FOUND_OR_ACCESS_DENIED"
    assert other.case_id == "case-b"
    assert other.case_status == "awaiting_customer"
    assert "shipped" not in other.final_response.lower()


def test_refund_eligibility_routes_to_persisted_review(tmp_path):
    path = tmp_path / "refund-agent.db"
    seed_database(path)

    class RefundService:
        def classify_complaint(self, messages, schema):
            return ComplaintTriage(complaint_type="refund_request", sentiment="negative", urgency="normal", order_id="ORD1001")

        def invoke_agent(self, messages, tools):
            return AIMessage(content="", tool_calls=[{"name": "check_refund_eligibility", "args": {"order_id": "ORD1001"}, "id": "refund-check", "type": "tool_call"}])

    output = make_agent(path, RefundService()).invoke("Please check refund eligibility for ORD1001")
    assert output.case_status == "escalated"
    assert output.tool_execution_summary[0]["tool_name"] == "check_refund_eligibility"
    assert output.ticket_id


def test_invalid_tool_arguments_return_structured_result(tmp_path):
    path = tmp_path / "bad-args.db"
    seed_database(path)

    class InvalidArgsService:
        def classify_complaint(self, messages, schema):
            return ComplaintTriage(complaint_type="general_inquiry", sentiment="neutral", urgency="normal")

        def invoke_agent(self, messages, tools):
            tool_messages = [message for message in messages if getattr(message, "type", "") == "tool"]
            if tool_messages:
                return AIMessage(content="I could not verify that order. Please check its ID.")
            return AIMessage(content="", tool_calls=[{"name": "get_order_status", "args": {"order_id": ""}, "id": "invalid-order", "type": "tool_call"}])

    output = make_agent(path, InvalidArgsService()).invoke("Check an order")
    assert output.case_status == "awaiting_customer"
    assert output.tool_execution_summary[0]["error_code"] == "INVALID_INPUT"


def test_invalid_input_fails_before_llm_and_graph_has_expected_nodes(tmp_path):
    path = tmp_path / "invalid.db"
    seed_database(path)
    agent = make_agent(path, MultiStepService())
    output = agent.invoke(" ")
    assert output.case_status == "failed"
    assert output.error["code"] == "INVALID_COMPLAINT"
    assert set(agent.graph.get_graph().nodes) >= {"validate_input", "triage", "assistant", "execute_tools", "observe_results", "validate_resolution", "escalate", "finalize_response"}


def test_transient_tool_result_is_retried_and_reported(tmp_path, monkeypatch):
    from langchain_core.tools import StructuredTool

    calls = []
    def flaky_lookup(order_id: str):
        calls.append(order_id)
        if len(calls) == 1:
            return {"success": False, "tool_name": "get_order_status", "data": None,
                    "error_code": "DATABASE_TEMPORARY_FAILURE", "message": "busy",
                    "retryable": True, "requires_human_review": False}
        return {"success": True, "tool_name": "get_order_status", "data": {"order_id": order_id},
                "error_code": None, "message": "OK", "retryable": False,
                "requires_human_review": False}

    tool = StructuredTool.from_function(flaky_lookup, name="get_order_status", description="Look up an order")
    monkeypatch.setattr("agents.nodes.get_approved_tools", lambda _context: [tool])

    class RetryToolService:
        def classify_complaint(self, messages, schema):
            return ComplaintTriage(complaint_type="order_status", sentiment="neutral", urgency="normal", order_id="ORD1001")

        def invoke_agent(self, messages, tools):
            if not any(getattr(item, "type", "") == "tool" for item in messages):
                return AIMessage(content="", tool_calls=[{"name": "get_order_status", "args": {"order_id": "ORD1001"}, "id": "flaky-1", "type": "tool_call"}])
            return AIMessage(content="I verified order ORD1001.")

    agent = make_agent(tmp_path / "unused.db", RetryToolService())
    output = agent.invoke("Check order ORD1001")
    assert output.case_status == "resolved"
    assert calls == ["ORD1001", "ORD1001"]
    assert output.total_tool_attempts == 2
    assert output.tool_execution_summary[0]["recovery_outcome"] == "recovered"
    assert any(event["event"] == "retry_scheduled" for event in output.recovery_events)


def test_explicit_ticket_status_overrides_missing_id_and_checks_scope(tmp_path):
    from database.repository import create_support_ticket, get_support_ticket

    path = tmp_path / "tickets.db"
    seed_database(path)
    ticket = "T-e48bcf20c5f9784a11e4"
    create_support_ticket(dict(ticket_id=ticket, customer_id="CUST0011", order_id="ORD1011",
        complaint_type="human_escalation", description="Review", priority="high", sentiment="negative",
        ticket_status="escalated", idempotency_key="example"), path)
    triage = ComplaintTriage(complaint_type="general_inquiry", sentiment="neutral",
                             urgency="normal", missing_information=["ticket_id"])
    service = SimpleService(triage, [])

    def check(owner, order, query):
        context = ToolContext(customer_id=owner, order_id=order, session_id="test", case_id="test",
                              database_path=str(path))
        return build_support_agent(context, llm_service=service).invoke(query)

    query = f"What is the status of ticket {ticket}?"
    for text in (query, query.upper()):
        result = check("CUST0011", "ORD1011", text)
        assert result.ticket_id == ticket and "escalated" in result.final_response
        assert [r["tool_name"] for r in result.tool_execution_summary] == ["get_support_ticket"]
    assert get_support_ticket("CUST0011", ticket, path)["ticket_status"] == "escalated"
    for owner, order in (("CUST0011", "ORD1031"), ("CUST0001", "ORD1001")):
        denied = check(owner, order, query)
        assert not denied.tool_execution_summary[0]["success"]
        assert "escalated" not in denied.final_response and not denied.ticket_id
    for text in ("What is my ticket status?", query + " And TICK0001?"):
        assert not check("CUST0011", "ORD1011", text).tool_execution_summary
    assert not check("guest_demo", None, query).tool_execution_summary


def test_model_cannot_create_damage_ticket_before_delivery(tmp_path):
    path = tmp_path / "damage.db"
    seed_database(path)
    context = ToolContext(customer_id="CUST0011", order_id="ORD1011", session_id="s", case_id="c", database_path=str(path))
    triage = ComplaintTriage(complaint_type="general_inquiry", sentiment="neutral", urgency="normal")
    response = AIMessage(content="", tool_calls=[{"name": "create_support_ticket", "id": "write",
        "args": {"order_id": "ORD1011", "complaint_category": "damaged_product", "description": "Damage"}}])
    agent = build_support_agent(context, llm_service=SimpleService(triage, [response]))
    result = agent.invoke("Can you help with a product issue?")
    assert result.case_status == "awaiting_customer"
    assert not result.tool_execution_summary and not result.ticket_id
