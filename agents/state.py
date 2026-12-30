"""Typed working state used between LangGraph nodes (not persisted yet)."""
from operator import add
from typing import Annotated, Any, Optional, TypedDict
from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    session_id: str
    case_id: str
    trusted_customer_id: str
    receipt_order: Optional[str]
    complaint: str
    order_id: Optional[str]
    complaint_type: str
    sentiment: str
    urgency: str
    missing_information: list[str]
    tool_results: Annotated[list[dict], add]
    last_tool_results: list[dict]
    tool_execution_count: int
    agent_step_count: int
    retry_count: int
    total_model_attempts: int
    total_tool_attempts: int
    fallbacks_used: int
    active_model: Optional[str]
    workflow_deadline_at: str
    output_correction_count: int
    recovery_events: Annotated[list[dict], add]
    approval_id: Optional[str]
    thread_id: Optional[str]
    proposed_amount_cents: Optional[int]
    approved_amount_cents: Optional[int]
    approval_decision_reference: Optional[str]
    action_execution_status: str
    refund_id: Optional[str]
    approval_interrupt_available: bool
    recovery_status: str
    last_error_code: Optional[str]
    failed_operation: Optional[str]
    execution_budget_remaining: dict[str, int]
    failed_call_counts: dict[str, int]
    observed_tool_result_count: int
    tool_result_start: int
    recovery_start: int
    event_start: int
    proposed_resolution: str
    requires_human_review: bool
    approval_required: bool
    approval_status: str
    pending_action: Optional[str]
    escalation_reason: Optional[str]
    ticket_id: Optional[str]
    case_status: str
    final_response: str
    error: Optional[dict]
    events: Annotated[list[dict], add]
