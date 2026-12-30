"""Application-controlled refund approval nodes, separate from model tools."""
import re
import sqlite3
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from langgraph.types import interrupt

from services.approval_service import ApprovalService
from services.refund_service import RefundExecutionService
from services.retry_service import RetryExecutor


def _requested_cents(complaint: str):
    match = re.search(r"\$\s*(\d+(?:\.\d{1,2})?)", complaint or "")
    if not match:
        return None
    try:
        return int((Decimal(match.group(1)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return None


def make_approval_nodes(context, database_path):
    approvals = ApprovalService(database_path, initialize_schema=False)
    refunds = RefundExecutionService(database_path)
    retry = RetryExecutor()

    def prepare_refund_approval(state):
        if context.guest or (context.order_id and context.order_id != state.get("order_id")):
            raise PermissionError("Refund outside conversation scope")
        result = next((item for item in reversed(state.get("last_tool_results", []))
                       if item.get("tool_name") == "check_refund_eligibility"), None)
        data = result.get("data") if isinstance(result, dict) else None
        if not result or not result.get("success") or not isinstance(data, dict) or not data.get("eligible"):
            return {"case_status": "failed", "error": {"code": "REFUND_NOT_VERIFIED", "message": "Current refund eligibility could not be verified."},
                    "events": [{"node": "prepare_refund_approval", "outcome": "eligibility_missing"}]}
        thread_id = state.get("thread_id")
        if not state.get("approval_interrupt_available") or not thread_id:
            return {"case_status": "failed", "error": {"code": "PERSISTENT_APPROVAL_REQUIRED", "message": "Refund approval requires a persistent workflow."},
                    "events": [{"node": "prepare_refund_approval", "outcome": "checkpoint_required"}]}
        amount = _requested_cents(state.get("complaint", ""))
        reason = (state.get("complaint") or "Customer requested a refund.").strip()[:500]
        try:
            request = retry.run(
                lambda: approvals.create_request(
                    session_id=context.session_id, thread_id=thread_id, case_id=context.case_id,
                    customer_id=context.customer_id, order_id=state.get("order_id"), reason=reason,
                    requested_amount_cents=amount, evidence=data),
                operation_name="approval.persist_request").value
        except (ValueError, PermissionError) as exc:
            return {"case_status": "failed", "error": {"code": "REFUND_APPROVAL_PREPARATION_FAILED", "message": str(exc)},
                    "events": [{"node": "prepare_refund_approval", "outcome": "blocked"}]}
        # create_request returns the original approval when this case is replayed.
        if request.execution_status == "simulated":
            return {"case_status": "resolved", "ticket_id": request.ticket_id,
                    "approval_id": request.approval_id, "approval_status": request.approval_status,
                    "action_execution_status": request.execution_status, "refund_id": request.refund_id,
                    "requires_human_review": False, "approval_required": False, "pending_action": None,
                    "proposed_resolution": "A simulated refund was already recorded for this ticket. "
                                           "Start a new conversation to request the remaining balance.",
                    "events": [{"node": "prepare_refund_approval", "outcome": "already_simulated"}]}
        return {"approval_id": request.approval_id, "ticket_id": request.ticket_id,
                "proposed_amount_cents": request.requested_amount_cents,
                "approval_required": True, "approval_status": request.approval_status,
                "pending_action": "simulated_refund", "requires_human_review": True,
                "case_status": "awaiting_approval", "action_execution_status": request.execution_status,
                "escalation_reason": None,
                "events": [{"node": "prepare_refund_approval", "outcome": "persisted",
                            "approval_id": request.approval_id, "ticket_id": request.ticket_id,
                            "amount_cents": request.requested_amount_cents}]}

    def human_approval(state):
        payload = {"approval_id": state.get("approval_id"), "ticket_id": state.get("ticket_id"),
                   "order_id": state.get("order_id"), "action_type": "simulated_refund",
                   "amount_cents": state.get("proposed_amount_cents"),
                   "currency": next((item.get("data", {}).get("currency") for item in reversed(state.get("last_tool_results", []))
                                     if isinstance(item.get("data"), dict)), "USD"),
                   "reason": (state.get("complaint") or "Refund requested")[:300],
                   "eligibility_summary": "Eligibility was checked against the current order and company policy.",
                   "instructions": "A configured supervisor must approve or reject this exact request."}
        # This node has no pre-interrupt writes. LangGraph may restart it on resume.
        interrupt(payload)
        return {"events": [{"node": "human_approval", "outcome": "resume_received"}]}

    def validate_approval_decision(state):
        try:
            request = approvals.get_for_workflow(state["approval_id"], session_id=context.session_id,
                                                 thread_id=state["thread_id"], case_id=context.case_id)
        except (KeyError, PermissionError) as exc:
            return {"approval_status": "invalid", "case_status": "failed", "requires_human_review": True,
                    "error": {"code": "APPROVAL_BINDING_INVALID", "message": str(exc)},
                    "events": [{"node": "validate_approval_decision", "outcome": "binding_failed"}]}
        approved_amount = request.requested_amount_cents if request.approval_status == "approved" else None
        if request.approval_status == "approved":
            approvals.record_event(approval_id=request.approval_id, action="refund_authorization_validated",
                                   outcome="approved", details={"order_id": request.order_id,
                                                                 "amount_cents": request.requested_amount_cents})
        return {"approval_status": request.approval_status,
                "approved_amount_cents": approved_amount,
                "approval_decision_reference": request.approval_id if request.approval_status != "pending" else None,
                "action_execution_status": request.execution_status,
                "case_status": "awaiting_approval" if request.approval_status == "pending" else state.get("case_status"),
                "events": [{"node": "validate_approval_decision", "outcome": "validated",
                            "approval_status": request.approval_status}]}

    def execute_approved_refund(state):
        try:
            persisted = approvals.get_for_workflow(state["approval_id"], session_id=context.session_id,
                                                   thread_id=state["thread_id"], case_id=context.case_id)
            execution = retry.run(
                lambda: refunds.execute_approved(
                    approval_id=state["approval_id"], session_id=context.session_id,
                    thread_id=state["thread_id"], customer_id=context.customer_id,
                    case_id=context.case_id, order_id=state["order_id"],
                    amount_cents=state["approved_amount_cents"], currency=persisted.currency),
                operation_name="refund.simulated_execute")
            if execution.value["status"] != "simulated":
                return {"action_execution_status": "blocked", "approval_status": "approved",
                        "requires_human_review": True, "approval_required": True,
                        "pending_action": "simulated_refund",
                        "escalation_reason": execution.value.get("reason", "Refund revalidation failed."),
                        "case_status": "in_progress",
                        "events": [{"node": "execute_approved_refund", "outcome": "blocked"}]}
            refund = execution.value["refund"]
            return {"action_execution_status": "simulated", "approval_status": "approved",
                    "refund_id": refund["refund_id"], "ticket_id": refund["ticket_id"],
                    "case_status": "resolved", "requires_human_review": False,
                    "approval_required": False, "pending_action": None,
                    "proposed_resolution": f"A simulated refund of {refund['amount_cents']} cents was recorded for order {refund['order_id']}. No real payment was processed.",
                    "events": [{"node": "execute_approved_refund", "outcome": "simulated",
                                "refund_id": refund["refund_id"], "amount_cents": refund["amount_cents"]}]}
        except Exception as exc:
            try:
                mark = (refunds.mark_execution_uncertain if isinstance(exc, sqlite3.OperationalError)
                        and not any(word in str(exc).lower() for word in ("locked", "busy"))
                        else refunds.mark_execution_failed)
                mark(state["approval_id"], session_id=context.session_id, thread_id=state["thread_id"])
            except Exception:
                pass
            uncertain = isinstance(exc, sqlite3.OperationalError) and not any(word in str(exc).lower() for word in ("locked", "busy"))
            return {"action_execution_status": "uncertain" if uncertain else "failed", "case_status": "failed",
                    "error": {"code": "SIMULATED_REFUND_EXECUTION_FAILED", "message": "The approved refund could not be confirmed as executed."},
                    "events": [{"node": "execute_approved_refund", "outcome": "failed",
                                "error_type": type(exc).__name__}]}

    def reject_refund(state):
        request = approvals.record_rejection(state["approval_id"], session_id=context.session_id,
                                             thread_id=state["thread_id"], case_id=context.case_id)
        return {"approval_status": "rejected", "action_execution_status": "not_started",
                "case_status": "resolved", "requires_human_review": False,
                "approval_required": False, "pending_action": None,
                "proposed_resolution": "Your refund request was not approved. No refund was issued. Please contact support if you need help with another option.",
                "ticket_id": request.ticket_id,
                "events": [{"node": "reject_refund", "outcome": "rejected", "approval_id": request.approval_id}]}

    return {"prepare_refund_approval": prepare_refund_approval,
            "human_approval": human_approval,
            "validate_approval_decision": validate_approval_decision,
            "execute_approved_refund": execute_approved_refund,
            "reject_refund": reject_refund}
