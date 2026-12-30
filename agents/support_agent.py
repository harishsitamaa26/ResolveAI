"""Reusable invocation interface around the compiled support graph."""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional
from langchain_core.messages import HumanMessage

from services.observability import invoke_graph
from agents.graph import build_support_graph
from agents.schemas import AgentConfig, AgentResult, ComplaintInput
from config.settings import settings as runtime_settings
from tools.schemas import ToolContext
from services import llm_service as default_llm_service


class SupportAgent:
    def __init__(self, execution_context: ToolContext, *, llm_service=default_llm_service,
                 approved_tools=None, checkpointer=None, config: Optional[AgentConfig] = None):
        self.context = execution_context if isinstance(execution_context, ToolContext) else ToolContext.model_validate(execution_context)
        self.config = config or AgentConfig(
            max_agent_steps=runtime_settings.max_agent_steps,
            max_tool_executions=runtime_settings.max_tool_executions,
            max_tool_retries=runtime_settings.max_tool_retries,
            max_model_attempts=runtime_settings.max_model_attempts,
            max_model_fallbacks=runtime_settings.max_model_fallbacks,
            workflow_deadline_seconds=runtime_settings.workflow_deadline_seconds,
            max_output_corrections=runtime_settings.max_output_corrections,
            max_conversation_messages=runtime_settings.max_conversation_messages,
        )
        self.llm_service = llm_service
        self.checkpointer = checkpointer
        self.graph = build_support_graph(self.context, self.llm_service, self.config, approved_tools, checkpointer)

    def _config(self, thread_id):
        return {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}

    def _result(self, state):
        result_start = state.get("tool_result_start", 0)
        event_start = state.get("event_start", 0)
        status = state.get("case_status", "failed")
        response = state.get("final_response")
        if not response and status == "awaiting_approval":
            response = "Your refund request is waiting for supervisor review. No refund has been issued."
        elif not response and status == "awaiting_customer":
            response = "Please provide the requested information so I can continue."
        elif not response:
            response = "I could not safely complete this request."
        return AgentResult(
            session_id=self.context.session_id,
            case_id=self.context.case_id,
            complaint_type=state.get("complaint_type", "unknown"),
            sentiment=state.get("sentiment", "neutral"),
            urgency=state.get("urgency", "normal"),
            final_response=response,
            case_status=status,
            tool_execution_summary=state.get("tool_results", [])[result_start:],
            execution_events=state.get("events", [])[event_start:],
            ticket_id=state.get("ticket_id"),
            requires_human_review=state.get("requires_human_review", False),
            error=state.get("error"),
            total_model_attempts=state.get("total_model_attempts", 0),
            total_tool_attempts=state.get("total_tool_attempts", 0),
            fallbacks_used=state.get("fallbacks_used", 0),
            active_model=state.get("active_model"),
            recovery_status=state.get("recovery_status", "not_needed"),
            recovery_events=state.get("recovery_events", [])[state.get("recovery_start", 0):],
            approval_id=state.get("approval_id"),
            approval_status=state.get("approval_status", "not_required"),
            action_execution_status=state.get("action_execution_status", "not_started"),
            refund_id=state.get("refund_id"),
        )

    def invoke(self, complaint: str, *, thread_id: Optional[str] = None,
               turn_id: Optional[str] = None) -> AgentResult:
        if self.checkpointer is not None and not thread_id:
            raise ValueError("A trusted thread_id is required when checkpointing is enabled")
        turn_id = str(turn_id or uuid.uuid4().hex)
        if not turn_id or len(turn_id) > 128:
            raise ValueError("turn_id must contain 1 to 128 characters")
        run_config = self._config(thread_id) if self.checkpointer is not None else None
        previous = self.graph.get_state(run_config) if run_config else None
        old = previous.values if previous and previous.values else {}
        old_messages = old.get("messages", [])
        matching_turn = any(getattr(message, "id", None) == turn_id for message in old_messages)
        if previous and previous.next:
            if matching_turn:
                return self._result(invoke_graph(self.graph, None, run_config, self.context, "recovery"))
            raise RuntimeError("This conversation has an incomplete workflow; resume it before adding another turn")
        if matching_turn:
            return self._result(old)
        try:
            ComplaintInput(complaint=complaint)
        except Exception:
            complaint = ""
        result_start = len(old.get("tool_results", []))
        event_start = len(old.get("events", []))
        initial = {
            "receipt_order": old.get("receipt_order") if old.get("case_id") == self.context.case_id else None,
            "complaint": complaint,
            "messages": [HumanMessage(content=complaint, id=turn_id)] if complaint else [],
            "tool_results": [], "tool_result_start": result_start, "event_start": event_start,
            "observed_tool_result_count": result_start,
            "tool_execution_count": 0, "agent_step_count": 0, "retry_count": 0,
            "total_model_attempts": 0, "total_tool_attempts": 0, "fallbacks_used": 0,
            "active_model": None,
            "workflow_deadline_at": (datetime.now(timezone.utc) + timedelta(seconds=self.config.workflow_deadline_seconds)).isoformat(),
            "recovery_start": len(old.get("recovery_events", [])),
            "output_correction_count": 0, "recovery_events": [], "recovery_status": "not_needed",
            "last_error_code": None, "failed_operation": None,
            "execution_budget_remaining": {"model_attempts": self.config.max_model_attempts,
                                           "tool_executions": self.config.max_tool_executions},
            "failed_call_counts": {}, "last_tool_results": [],
            "proposed_resolution": "", "final_response": "", "requires_human_review": False,
            "approval_required": False, "approval_status": "not_required", "pending_action": None,
            "escalation_reason": None, "ticket_id": None, "case_status": "in_progress",
            "error": None, "complaint_type": "unknown", "sentiment": "neutral",
            "urgency": "normal", "order_id": None, "missing_information": [], "events": [],
            "session_id": self.context.session_id, "case_id": self.context.case_id,
            "thread_id": thread_id, "approval_interrupt_available": self.checkpointer is not None,
            "approval_id": None, "proposed_amount_cents": None, "approved_amount_cents": None,
            "approval_decision_reference": None, "action_execution_status": "not_started", "refund_id": None,
            "trusted_customer_id": self.context.customer_id,
        }
        state = invoke_graph(self.graph, initial, run_config, self.context,
                             "follow_up" if old_messages else "initial")
        return self._result(state)

    def resume_pending(self, *, thread_id: str) -> AgentResult:
        if self.checkpointer is None:
            raise RuntimeError("Pending workflow recovery requires a persistent checkpointer")
        run_config = self._config(thread_id)
        snapshot = self.graph.get_state(run_config)
        if not snapshot.next:
            return self._result(snapshot.values or {})
        return self._result(invoke_graph(self.graph, None, run_config, self.context, "recovery"))


def build_support_agent(execution_context: ToolContext, *, llm_service=default_llm_service,
                        approved_tools=None, checkpointer=None, config: Optional[AgentConfig] = None) -> SupportAgent:
    """Build a reusable agent for one trusted customer/session/case context."""
    return SupportAgent(execution_context, llm_service=llm_service, approved_tools=approved_tools,
                        checkpointer=checkpointer, config=config)
