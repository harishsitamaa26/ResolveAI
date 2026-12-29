"""Validated agent inputs, triage output, configuration, and final result."""
from typing import Literal, Optional
from pydantic import BaseModel, Field


ComplaintType = Literal[
    "order_status", "delivery_delay", "lost_shipment", "damaged_product",
    "refund_request", "replacement_request", "cancellation_request",
    "general_inquiry", "fraud_sensitive", "unknown",
]


class ComplaintTriage(BaseModel):
    complaint_type: ComplaintType
    sentiment: Literal["positive", "neutral", "negative", "very_negative"]
    urgency: Literal["low", "normal", "high", "urgent"]
    order_id: Optional[str] = None
    missing_information: list[str] = Field(default_factory=list)
    rationale: str = Field(default="", max_length=300)


class AgentConfig(BaseModel):
    max_agent_steps: int = Field(default=20, ge=1, le=20)
    max_tool_executions: int = Field(default=15, ge=1, le=40)
    max_repeated_failed_calls: int = Field(default=2, ge=2, le=5)
    max_conversation_messages: int = Field(default=40, ge=16, le=400)
    max_tool_retries: int = Field(default=2, ge=0, le=5)
    max_model_attempts: int = Field(default=9, ge=1, le=30)
    max_model_fallbacks: int = Field(default=1, ge=0, le=1)
    workflow_deadline_seconds: int = Field(default=120, ge=5, le=900)
    max_output_corrections: int = Field(default=1, ge=0, le=2)


class ComplaintInput(BaseModel):
    complaint: str = Field(min_length=1, max_length=4000)


class AgentResult(BaseModel):
    session_id: str
    case_id: str
    complaint_type: str
    sentiment: str
    urgency: str
    final_response: str
    case_status: Literal["resolved", "awaiting_customer", "awaiting_approval", "escalated", "failed"]
    tool_execution_summary: list[dict] = Field(default_factory=list)
    execution_events: list[dict] = Field(default_factory=list)
    ticket_id: Optional[str] = None
    requires_human_review: bool = False
    error: Optional[dict] = None
    total_model_attempts: int = 0
    total_tool_attempts: int = 0
    fallbacks_used: int = 0
    active_model: Optional[str] = None
    recovery_status: str = "not_needed"
    recovery_events: list[dict] = Field(default_factory=list)
    approval_id: Optional[str] = None
    approval_status: str = "not_required"
    action_execution_status: str = "not_started"
    refund_id: Optional[str] = None
