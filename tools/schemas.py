"""Pydantic schemas for trusted tool context and model supplied arguments."""
from typing import Literal, Optional

from pydantic import BaseModel, Field


class ToolContext(BaseModel):
    """Trusted session state. Injected into tool closures, never model arguments."""
    customer_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    database_path: Optional[str] = None
    demo_transient_tool_failure: bool = False
    order_id: Optional[str] = Field(default=None, min_length=1)

    @property
    def guest(self):
        return self.customer_id.startswith("guest_")

    def require_order(self, requested):
        if self.guest or (self.order_id and requested is not None and requested != self.order_id):
            raise PermissionError
        return self.order_id or requested


class OrderArgs(BaseModel):
    order_id: str = Field(min_length=1, description="The customer's order identifier")


class EmptyArgs(BaseModel):
    """No model supplied arguments; identity is trusted execution context."""


class PolicyArgs(BaseModel):
    category: str = Field(min_length=1, max_length=60, description="A supported category or a value to check for a safe unknown-category response")


class TicketCreateArgs(BaseModel):
    order_id: Optional[str] = None
    complaint_category: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=2000)
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    sentiment: Literal["positive", "neutral", "negative", "very_negative"] = "neutral"


class TicketIdArgs(BaseModel):
    ticket_id: str = Field(min_length=1)


class TicketUpdateArgs(BaseModel):
    ticket_id: str = Field(min_length=1)
    ticket_status: Literal["open", "in_progress", "resolved", "closed"]
    resolution: Optional[str] = Field(default=None, max_length=1000)


class RefundEligibilityArgs(OrderArgs):
    pass


class ReplacementEligibilityArgs(OrderArgs):
    complaint_category: str = Field(min_length=1, max_length=60)


class EscalationArgs(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)
    priority: Literal["low", "normal", "high", "urgent"] = "high"
    order_id: Optional[str] = None


class ToolResult(BaseModel):
    success: bool
    tool_name: str
    data: dict = Field(default_factory=dict)
    error_code: Optional[str] = None
    message: str
    retryable: bool = False
    requires_human_review: bool = False
