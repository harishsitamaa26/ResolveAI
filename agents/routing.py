"""Conditional edge decisions for the support workflow."""


def after_validation(state):
    return "finalize_response" if state.get("case_status") == "failed" else "triage"


def after_triage(state):
    if state.get("case_status") == "failed":
        return "finalize_response"
    if state.get("requires_human_review"):
        return "escalate"
    if state.get("missing_information"):
        return "finalize_response"
    return "assistant"


def after_assistant(state):
    if state.get("case_status") == "awaiting_customer":
        return "finalize_response"
    if state.get("requires_human_review"):
        return "finalize_response"
    if state.get("case_status") == "failed":
        return "finalize_response"
    message = state.get("messages", [])[-1] if state.get("messages") else None
    return "execute_tools" if getattr(message, "tool_calls", None) else "validate_resolution"


def after_tools(state):
    if state.get("case_status") in {"failed", "resolved"}:
        return "finalize_response"
    latest = state.get("last_tool_results", [])
    refund_check = next((item for item in reversed(latest) if item.get("tool_name") == "check_refund_eligibility"), None)
    if refund_check and refund_check.get("success") and isinstance(refund_check.get("data"), dict) and refund_check["data"].get("eligible") is True:
        if state.get("approval_interrupt_available"):
            return "prepare_refund_approval"
        return "escalate"
    if state.get("requires_human_review"):
        return "escalate"
    return "assistant"


def after_prepare_approval(state):
    return "human_approval" if state.get("approval_status") == "pending" else "finalize_response"


def after_approval_validation(state):
    status = state.get("approval_status")
    if status == "approved":
        return "execute_approved_refund"
    if status == "rejected":
        return "reject_refund"
    if status == "pending":
        return "human_approval"
    return "escalate"


def after_refund_execution(state):
    return "escalate" if state.get("requires_human_review") else "finalize_response"


def after_resolution(state):
    return "escalate" if state.get("requires_human_review") else "finalize_response"
