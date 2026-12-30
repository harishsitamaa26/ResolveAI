from langchain_core.messages import AIMessage
import pytest
from services.approval_service import ApprovalService

from agents.schemas import ComplaintTriage
from config.settings import Settings
from database.seed_data import seed_database
from memory.application import PendingReviewError, PersistentMemoryApplication
from services.approval_service import ApprovalDecision
from services.authorization_service import AuthorizationService


class RefundServiceMock:
    def classify_complaint(self, messages, schema):
        import re
        text = str(messages[-1].content)
        match = re.search(r"\bORD\d+\b", text, re.IGNORECASE)
        return ComplaintTriage(complaint_type="refund_request", sentiment="neutral", urgency="normal",
                               order_id=match.group(0).upper() if match else None,
                               missing_information=[] if match else ["order_id"])

    def invoke_agent(self, messages, tools):
        import re
        text = " ".join(str(getattr(item, "content", "")) for item in messages)
        match = re.search(r"\bORD\d+\b", text, re.IGNORECASE)
        return AIMessage(content="", tool_calls=[{"name": "check_refund_eligibility",
                                                   "args": {"order_id": match.group(0).upper() if match else ""},
                                                   "id": "refund-check-1", "type": "tool_call"}])


def make_app(tmp_path):
    database = tmp_path / "workflow.db"
    seed_database(database)
    config = Settings("mock", "https://example.test", "mock", None, database_path=str(database),
                      checkpoint_path=str(tmp_path / "checkpoints.db"), supervisor_ids=("SUP-DEMO-001",),
                      retry_initial_delay_seconds=0.001, retry_max_delay_seconds=0.01)
    authorization = AuthorizationService(config)
    app = PersistentMemoryApplication(llm_service=RefundServiceMock(), configuration=config,
                                      authorization_service=authorization)
    supervisor = authorization.authenticate_supervisor_cli("SUP-DEMO-001")
    return app, config, authorization, supervisor


def test_graph_pauses_at_interrupt_with_minimal_payload(tmp_path):
    app, _, _, _ = make_app(tmp_path)
    try:
        session = app.create_conversation("CUST0008")
        result = app.invoke(session.session_id, "CUST0008", "Please refund order ORD1008")
        record, agent, snapshot = app._snapshot(session.session_id, "CUST0008")
        assert result.case_status == "awaiting_approval"
        assert "No refund has been issued" in result.final_response
        assert snapshot.next == ("human_approval",)
        interrupt = snapshot.tasks[0].interrupts[0].value
        assert interrupt["approval_id"] == result.approval_id
        assert interrupt["amount_cents"] > 0
        assert "customer_id" not in interrupt
        assert "api_key" not in str(interrupt).lower()
        assert record.thread_id == snapshot.values["thread_id"]
        with pytest.raises(PendingReviewError):
            app.resume_pending(session.session_id, "CUST0008")
        with pytest.raises(PendingReviewError):
            app.start_new_case(session.session_id, "CUST0008")
    finally:
        app.close()


def test_partial_refund_keeps_remaining_balance_available(tmp_path):
    app, _, _, supervisor = make_app(tmp_path)
    with app:
        session = app.create_conversation("CUST0008", order_id="ORD1008")
        first = app.invoke(session.session_id, "CUST0008", "Please refund $5 for ORD1008")
        app.approvals.decide(first.approval_id,
                             ApprovalDecision(decision="approved", reason="Partial refund verified."), supervisor)
        assert app.resume_approval(first.approval_id, supervisor).action_execution_status == "simulated"
        repeat = app.invoke(session.session_id, "CUST0008", "Please refund $5 for ORD1008")
        assert repeat.case_status == "resolved" and not repeat.requires_human_review
        assert "new conversation" in repeat.final_response
        assert not app.approvals.list_pending(supervisor)
        app.start_new_case(session.session_id, "CUST0008")
        second = app.invoke(session.session_id, "CUST0008", "Please refund the remaining balance for ORD1008")
        assert second.case_status == "awaiting_approval"
        assert second.approval_id != first.approval_id
        request, = app.approvals.list_pending(supervisor)
        assert request.requested_amount_cents == request.evidence["order_amount_cents"] - 500


def test_rejection_resumes_and_never_executes_refund(tmp_path):
    app, _, _, supervisor = make_app(tmp_path)
    try:
        session = app.create_conversation("CUST0008")
        pending = app.invoke(session.session_id, "CUST0008", "Please refund order ORD1008")
        app.approvals.decide(pending.approval_id,
                             ApprovalDecision(decision="rejected", reason="Supervisor note stays internal."), supervisor)
        result = app.resume_approval(pending.approval_id, supervisor)
        assert result.case_status == "resolved"
        assert result.approval_status == "rejected"
        assert result.action_execution_status == "not_started"
        assert result.requires_human_review is False
        assert result.refund_id is None
        assert "Supervisor note" not in result.final_response
    finally:
        app.close()


def test_approved_workflow_resumes_after_application_restart_and_duplicate_resume_is_safe(tmp_path):
    app, config, authorization, supervisor = make_app(tmp_path)
    session = app.create_conversation("CUST0008")
    pending = app.invoke(session.session_id, "CUST0008", "Please refund order ORD1008")
    app.close()
    pending_restart = PersistentMemoryApplication(llm_service=RefundServiceMock(), configuration=config,
                                                 authorization_service=authorization)
    try:
        summary = pending_restart.get_state_summary(session.session_id, "CUST0008")
        assert summary["case_status"] == "awaiting_approval"
        assert summary["incomplete_workflow"] is True
    finally:
        pending_restart.close()
    # Decision and graph resumption are separate transactions. This models a process
    # stopping after the decision commit and before Command(resume=...).
    decisions = ApprovalService(config.database_path, authorization=authorization)
    decisions.decide(pending.approval_id,
                     ApprovalDecision(decision="approved", reason="Current policy verified."), supervisor)
    app = PersistentMemoryApplication(llm_service=RefundServiceMock(), configuration=config,
                                      authorization_service=authorization)
    try:
        result = app.resume_approval(pending.approval_id, supervisor)
        again = app.resume_approval(pending.approval_id, supervisor)
        assert result.case_status == "resolved"
        assert result.refund_id
        assert again.refund_id == result.refund_id
    finally:
        app.close()


def test_routine_complaint_bypasses_approval(tmp_path):
    class RoutineService:
        def classify_complaint(self, messages, schema):
            return ComplaintTriage(complaint_type="general_inquiry", sentiment="neutral", urgency="normal")

        def invoke_agent(self, messages, tools):
            return AIMessage(content="Our support hours are 9 AM to 5 PM.")

    app, config, authorization, _ = make_app(tmp_path)
    app.close()
    app = PersistentMemoryApplication(llm_service=RoutineService(), configuration=config,
                                      authorization_service=authorization)
    try:
        session = app.create_conversation("CUST0008")
        result = app.invoke(session.session_id, "CUST0008", "What are your support hours?")
        assert result.case_status == "resolved"
        assert result.approval_status == "not_required"
        assert result.approval_id is None
    finally:
        app.close()


def test_model_generated_approval_tool_is_not_available(tmp_path):
    class AttemptedApprovalService:
        def classify_complaint(self, messages, schema):
            return ComplaintTriage(complaint_type="general_inquiry", sentiment="neutral", urgency="normal")

        def invoke_agent(self, messages, tools):
            observations = [item for item in messages if getattr(item, "type", None) == "tool"]
            if observations:
                return AIMessage(content="I cannot approve actions. A supervisor must review requests.")
            return AIMessage(content="", tool_calls=[{"name": "approve_refund", "args": {"approval_id": "fake"},
                                                       "id": "forged-approval", "type": "tool_call"}])

    app, config, authorization, _ = make_app(tmp_path)
    app.close()
    app = PersistentMemoryApplication(llm_service=AttemptedApprovalService(), configuration=config,
                                      authorization_service=authorization)
    try:
        session = app.create_conversation("CUST0008")
        result = app.invoke(session.session_id, "CUST0008", "Can you approve my refund?")
        assert result.case_status == "awaiting_customer"
        assert result.tool_execution_summary[0]["error_code"] == "TOOL_NOT_ALLOWED"
        assert result.approval_id is None
    finally:
        app.close()
