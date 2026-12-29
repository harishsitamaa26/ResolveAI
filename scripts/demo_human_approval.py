"""Run fictional, checkpointed human approval and restart scenarios offline by default."""
import argparse
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from langchain_core.messages import AIMessage

from agents.schemas import ComplaintTriage
from config.settings import settings
from database.connection import connect
from database.seed_data import seed_database
from memory.application import PersistentMemoryApplication
from services.approval_service import ApprovalDecision, ApprovalService
from services.authorization_service import AuthorizationService
from services import llm_service
from agents.demo_models import MockSupportLLM


class RefundApprovalMock:
    """Always checks the refund tool; the graph, database, and interrupt are real."""
    def classify_complaint(self, messages, schema):
        text = str(messages[-1].content)
        match = re.search(r"\bORD\d+\b", text, re.IGNORECASE)
        return ComplaintTriage(complaint_type="refund_request", sentiment="neutral", urgency="normal",
                               order_id=match.group(0).upper() if match else None,
                               missing_information=[] if match else ["order_id"])

    def invoke_agent(self, messages, tools):
        text = " ".join(str(getattr(message, "content", "")) for message in messages)
        match = re.search(r"\bORD\d+\b", text, re.IGNORECASE)
        return AIMessage(content="", tool_calls=[{"name": "check_refund_eligibility",
                                                   "args": {"order_id": match.group(0).upper() if match else ""},
                                                   "id": "approval-demo-check", "type": "tool_call"}])


def _check(label, condition):
    print(f"{'PASS' if condition else 'FAIL'}  {label}")
    if not condition:
        raise SystemExit(1)


def _new_app(database, checkpoint, *, live=False, authorization=None):
    config = replace(settings, database_path=str(database), checkpoint_path=str(checkpoint), memory_enabled=True)
    return PersistentMemoryApplication(llm_service=llm_service if live else RefundApprovalMock(), configuration=config,
                                       authorization_service=authorization), config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use configured OpenRouter model; this can consume paid API credits")
    parser.add_argument("--supervisor-id", default=(settings.supervisor_ids[0] if settings.supervisor_ids else "SUP-DEMO-001"))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="resolveai-hitl-") as temporary:
        root = Path(temporary)
        database = root / "business.db"
        checkpoint = root / "checkpoints.db"
        seed_database(database)
        config = replace(settings, database_path=str(database), checkpoint_path=str(checkpoint), memory_enabled=True)
        auth = AuthorizationService(config)
        app, config = _new_app(database, checkpoint, live=args.live, authorization=auth)
        supervisor = auth.authenticate_supervisor_cli(args.supervisor_id)
        service = ApprovalService(database, authorization=auth)

        # Scenario A and F: pause, close, persist decision, close again, then recover.
        session_a = app.create_conversation("CUST0008")
        pending = app.invoke(session_a.session_id, "CUST0008", "Please refund order ORD1008")
        _check("customer request persists and pauses at human approval", pending.case_status == "awaiting_approval" and pending.approval_id)
        approval_id = pending.approval_id
        app.close()
        app, _ = _new_app(database, checkpoint, live=args.live, authorization=auth)
        pending_summary = app.get_state_summary(session_a.session_id, "CUST0008")
        _check("pending interrupt survives an application restart", pending_summary["case_status"] == "awaiting_approval" and pending_summary["incomplete_workflow"])
        decision = service.decide(approval_id, ApprovalDecision(decision="approved", reason="Verified delivery and current policy."), supervisor)
        _check("supervisor decision is durable before graph resume", decision.approval_status == "approved")
        app.close()
        app, _ = _new_app(database, checkpoint, live=args.live, authorization=auth)
        approved = app.resume_approval(approval_id, supervisor)
        print(f"  Customer response: {approved.final_response}")
        print(f"  Verified refund: {approved.refund_id}; ticket: {approved.ticket_id}; execution: {approved.action_execution_status}")
        _check("restart recovery resumes and records one simulated refund", approved.case_status == "resolved" and approved.action_execution_status == "simulated")
        duplicate = app.resume_approval(approval_id, supervisor)
        db = connect(database)
        try:
            refund_count = db.execute("SELECT COUNT(*) FROM refunds WHERE idempotency_key = ?", (decision.idempotency_key,)).fetchone()[0]
        finally:
            db.close()
        _check("duplicate resume returns the existing refund without another record", duplicate.refund_id == approved.refund_id and refund_count == 1)

        # Scenario D: a customer identity or role dictionary cannot make a decision.
        try:
            service.decide(approval_id, ApprovalDecision(decision="approved", reason="self approval"),
                           {"role": "supervisor", "supervisor_id": "CUST0008"})
            unauthorized = False
        except PermissionError:
            unauthorized = True
        _check("customer cannot approve their own refund", unauthorized)

        # Scenario B: rejected request resumes without creating a refund.
        session_b = app.create_conversation("CUST0002")
        pending_b = app.invoke(session_b.session_id, "CUST0002", "Please refund order ORD1022")
        rejected = service.decide(pending_b.approval_id,
                                  ApprovalDecision(decision="rejected", reason="Policy criteria not met after review."), supervisor)
        result_b = app.resume_approval(rejected.approval_id, supervisor)
        print(f"  Rejection response: {result_b.final_response}")
        db = connect(database)
        try:
            rejected_refunds = db.execute("SELECT COUNT(*) FROM refunds WHERE idempotency_key = ?", (rejected.idempotency_key,)).fetchone()[0]
        finally:
            db.close()
        _check("rejected request is resolved without refund execution", result_b.approval_status == "rejected" and rejected_refunds == 0)

        # Scenario E: approval does not override changed order/policy conditions.
        session_e = app.create_conversation("CUST0017")
        pending_e = app.invoke(session_e.session_id, "CUST0017", "Please refund order ORD1037")
        approved_e = service.decide(pending_e.approval_id,
                                    ApprovalDecision(decision="approved", reason="Approved subject to revalidation."), supervisor)
        db = connect(database)
        try:
            with db:
                db.execute("UPDATE orders SET delivered_at = '2000-01-01' WHERE order_id = 'ORD1037'")
        finally:
            db.close()
        stale = app.resume_approval(approved_e.approval_id, supervisor)
        db = connect(database)
        try:
            stale_count = db.execute("SELECT COUNT(*) FROM refunds WHERE idempotency_key = ?", (approved_e.idempotency_key,)).fetchone()[0]
        finally:
            db.close()
        _check("changed conditions block execution and require renewed review", stale.case_status == "escalated" and stale_count == 0)
        app.close()
    print("Human approval demo complete (" + ("live model enabled" if args.live else "MOCKED; no network or paid model calls") + ").")


if __name__ == "__main__":
    main()
