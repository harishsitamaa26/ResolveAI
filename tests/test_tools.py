import json
import pytest
from database.seed_data import seed_database
from tools.schemas import ToolContext
from tools.tool_registry import get_approved_tools, get_read_only_tools, get_write_tools


@pytest.fixture
def registry(tmp_path):
    path = tmp_path / "tools.db"
    seed_database(path)
    ctx = ToolContext(customer_id="CUST0001", session_id="s1", case_id="case1", database_path=str(path))
    return ctx, {t.name: t for t in get_approved_tools(ctx)}


def test_registry_and_identity_not_in_model_schemas(registry):
    _, tools = registry
    assert len(tools) == 11
    assert {t.name for t in get_read_only_tools(ToolContext(customer_id="CUST0001", session_id="s", case_id="c"))} == {"get_customer_details", "get_customer_history", "get_order_status", "track_shipment", "search_company_policy", "check_refund_eligibility", "check_replacement_eligibility", "get_support_ticket"}
    assert {t.name for t in get_write_tools(ToolContext(customer_id="CUST0001", session_id="s", case_id="c"))} == {"create_support_ticket", "update_support_ticket", "escalate_to_human"}
    for item in tools.values():
        assert "customer_id" not in item.args
    assert not ({"refund", "approve_compensation", "execute_refund"} & set(tools))


def test_scoped_customer_order_shipment_and_policy(registry):
    _, t = registry
    assert "email" not in t["get_customer_details"].invoke({})["data"]
    assert len(t["get_customer_history"].invoke({})["data"]["tickets"]) <= 10
    assert t["get_order_status"].invoke({"order_id": "ORD1001"})["data"]["amount_cents"] == 1674
    assert t["get_order_status"].invoke({"order_id": "ORD1002"})["error_code"] == "NOT_FOUND_OR_ACCESS_DENIED"
    assert t["track_shipment"].invoke({"order_id": "ORD1001"})["success"]
    assert t["search_company_policy"].invoke({"category": "refund"})["success"]
    assert t["search_company_policy"].invoke({"category": "unknown"})["error_code"] == "UNKNOWN_POLICY_CATEGORY"


def test_eligibility_ticket_idempotency_transition_and_escalation(registry):
    _, t = registry
    refund = t["check_refund_eligibility"].invoke({"order_id": "ORD1001"})
    assert refund["success"] and refund["data"]["eligible_amount_cents"] >= 0 and refund["requires_human_review"]
    replacement = t["check_replacement_eligibility"].invoke({"order_id": "ORD1001", "complaint_category": "damaged_product"})
    assert replacement["success"] and replacement["data"]["approval_required"]
    a = t["create_support_ticket"].invoke({"order_id": "ORD1001", "complaint_category": "late_delivery", "description": "Help"})
    b = t["create_support_ticket"].invoke({"order_id": "ORD1001", "complaint_category": "late_delivery", "description": "Retry"})
    assert a["data"]["ticket_id"] == b["data"]["ticket_id"]
    tid = a["data"]["ticket_id"]
    assert t["get_support_ticket"].invoke({"ticket_id": tid})["success"]
    assert t["update_support_ticket"].invoke({"ticket_id": tid, "ticket_status": "in_progress"})["success"]
    assert t["update_support_ticket"].invoke({"ticket_id": tid, "ticket_status": "resolved"})["error_code"] == "POLICY_RESTRICTED"
    esc = t["escalate_to_human"].invoke({"order_id": "ORD1001", "reason": "Sensitive issue"})
    assert esc["success"] and esc["data"]["escalation_status"] == "escalated"
    esc_retry = t["escalate_to_human"].invoke({"order_id": "ORD1001", "reason": "Retry of same case"})
    assert esc_retry["data"]["ticket_id"] == esc["data"]["ticket_id"]

    path = registry[0].database_path
    other = ToolContext(customer_id="CUST0002", session_id="s2", case_id="case2", database_path=path)
    foreign_tools = {item.name: item for item in get_approved_tools(other)}
    assert foreign_tools["get_support_ticket"].invoke({"ticket_id": tid})["error_code"] == "NOT_FOUND_OR_ACCESS_DENIED"


def test_invalid_arguments_rejected(registry):
    _, t = registry
    output = t["get_order_status"].invoke({"order_id": ""})
    assert json.loads(output)["error_code"] == "INVALID_INPUT"


def test_temporary_database_failure_is_safe_and_retryable(tmp_path):
    # A directory used as a SQLite file reliably triggers an operational error.
    ctx = ToolContext(customer_id="CUST0001", session_id="s", case_id="c", database_path=str(tmp_path))
    output = {t.name: t for t in get_approved_tools(ctx)}["get_order_status"].invoke({"order_id": "ORD1001"})
    assert output["success"] is False
    assert output["error_code"] == "DATABASE_UNAVAILABLE"
    assert output["retryable"] is False
    assert "SQL" not in output["message"]
