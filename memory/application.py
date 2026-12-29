"""Application boundary joining trusted sessions, persistent graph state, and the agent."""
from typing import Optional
import sqlite3
from langgraph.types import Command

from agents.schemas import AgentConfig, AgentResult
from services.observability import invoke_graph
from agents.support_agent import build_support_agent
from config.settings import Settings, settings
from database.repository import get_customer, get_customer_order
from memory.checkpoint_manager import CheckpointManager, CheckpointStorageError
from memory.thread_lock import exclusive_turn, thread_lock
from memory.session_manager import SessionManager, SessionRecord
from tools.schemas import ToolContext
from services.approval_service import ApprovalService
from services.authorization_service import AuthorizationService, SupervisorContext


class MemoryDisabledError(RuntimeError):
    """Persistent memory is required by this application but disabled by config."""


class PendingReviewError(RuntimeError):
    """The active case has pending human review and must not be overwritten."""


class PersistentMemoryApplication:
    """Customer-authorized facade; it never accepts a model-generated thread ID."""
    def __init__(self, *, llm_service, configuration: Settings = settings,
                 checkpoint_path: Optional[str] = None,
                 authorization_service: Optional[AuthorizationService] = None,
                 enable_mock_fault_simulation: bool = False):
        if not configuration.memory_enabled:
            raise MemoryDisabledError("MEMORY_ENABLED is false; persistent application startup was refused.")
        self.configuration = configuration
        self.checkpoints = CheckpointManager(checkpoint_path or configuration.checkpoint_path,
                                             timeout_seconds=configuration.checkpoint_timeout_seconds)
        try:
            self.sessions = SessionManager(str(self.checkpoints.path),
                                           timeout_seconds=configuration.checkpoint_timeout_seconds)
        except Exception:
            self.checkpoints.close()
            raise
        self.llm_service = llm_service
        self.authorization = authorization_service or AuthorizationService(configuration)
        self.enable_mock_fault_simulation = enable_mock_fault_simulation
        self.approvals = ApprovalService(configuration.database_path, authorization=self.authorization)
        self._closed = False

    def create_conversation(self, trusted_customer_id: str, *, order_id=None) -> SessionRecord:
        self._ensure_open()
        if trusted_customer_id.startswith("guest_"):
            if order_id is not None:
                raise PermissionError
            return self.sessions.create_session(trusted_customer_id)
        if order_id is not None:
            if not get_customer_order(trusted_customer_id, order_id, self.configuration.database_path):
                raise PermissionError
        elif get_customer(trusted_customer_id, self.configuration.database_path) is None:
            raise ValueError("Customer identity is not present in the configured demo database")
        return self.sessions.create_session(trusted_customer_id, order_id=order_id)

    def list_conversations(self, trusted_customer_id: str, *, order_id=None, limit: int = 50) -> list[SessionRecord]:
        self._ensure_open()
        return self.sessions.list_sessions(trusted_customer_id, order_id=order_id, limit=limit)

    @exclusive_turn
    def start_new_case(self, session_id: str, trusted_customer_id: str) -> SessionRecord:
        self._ensure_open()
        # Ownership is checked before the active case ID is rotated.
        record = self.sessions.get_session(session_id, trusted_customer_id)
        if self.approvals.has_pending_for_session(session_id):
            raise PendingReviewError("This session has a refund awaiting supervisor review.")
        _, agent, run_config = self._authorized_agent(session_id, trusted_customer_id)
        snapshot = agent.graph.get_state(run_config)
        if snapshot.next and (snapshot.values or {}).get("case_status") == "awaiting_approval":
            raise PendingReviewError("Resolve the saved approval workflow before starting a new case.")
        return self.sessions.start_new_case(session_id, trusted_customer_id)

    def get_conversation(self, session_id: str, trusted_customer_id: str) -> SessionRecord:
        self._ensure_open()
        return self.sessions.get_session(session_id, trusted_customer_id)

    def get_by_thread(self, thread_id: str, trusted_customer_id: str) -> SessionRecord:
        self._ensure_open()
        return self.sessions.get_by_thread(thread_id, trusted_customer_id)

    def _ensure_open(self):
        if self._closed:
            raise RuntimeError("Persistent memory application is closed")

    def _authorized_agent(self, session_id: str, trusted_customer_id: str, *, demo_transient_tool_failure: bool = False):
        record = self.sessions.get_session(session_id, trusted_customer_id)
        context = ToolContext(customer_id=trusted_customer_id, order_id=record.order_id, session_id=record.session_id,
                              case_id=record.case_id, database_path=self.configuration.database_path,
                              demo_transient_tool_failure=(self.enable_mock_fault_simulation and demo_transient_tool_failure))
        config = AgentConfig(
            max_agent_steps=self.configuration.max_agent_steps,
            max_tool_executions=self.configuration.max_tool_executions,
            max_tool_retries=self.configuration.max_tool_retries,
            max_model_attempts=self.configuration.max_model_attempts,
            max_model_fallbacks=self.configuration.max_model_fallbacks,
            workflow_deadline_seconds=self.configuration.workflow_deadline_seconds,
            max_output_corrections=self.configuration.max_output_corrections,
            max_conversation_messages=self.configuration.max_conversation_messages,
        )
        agent = build_support_agent(context, llm_service=self.llm_service,
                                    checkpointer=self.checkpoints.saver, config=config)
        return record, agent, {"configurable": {"thread_id": record.thread_id, "checkpoint_ns": ""}}

    @exclusive_turn
    def invoke(self, session_id: str, trusted_customer_id: str, complaint: str, *, turn_id: Optional[str] = None,
               simulate_transient_tool_failure: bool = False) -> AgentResult:
        """Verify ownership, append one customer turn, and persist its graph state."""
        self._ensure_open()
        if simulate_transient_tool_failure and not self.enable_mock_fault_simulation:
            raise PermissionError("Fault simulation is available only in mock demo mode")
        record, agent, run_config = self._authorized_agent(session_id, trusted_customer_id,
                                                           demo_transient_tool_failure=simulate_transient_tool_failure)
        snapshot = agent.graph.get_state(run_config)
        saved = snapshot.values or {}
        same_turn = bool(turn_id and any(getattr(message, "id", None) == turn_id for message in saved.get("messages", [])))
        if same_turn and "human_approval" in snapshot.next:
            return agent._result(saved)
        if (saved.get("case_id") == record.case_id
                and saved.get("approval_status") == "pending" and not same_turn):
            raise PendingReviewError("This case is waiting for human review. Start a new case before submitting a different request.")
        try:
            output = agent.invoke(complaint, thread_id=record.thread_id, turn_id=turn_id)
        except sqlite3.Error as exc:
            raise CheckpointStorageError("Persistent graph state could not be saved or restored.") from exc
        self.sessions.update_status(session_id, trusted_customer_id, output.case_status)
        if output.case_status == "awaiting_approval" and output.approval_id:
            self.approvals.record_event(approval_id=output.approval_id,
                                        action="approval_workflow_interrupted", outcome="pending")
        return output

    @exclusive_turn
    def resume_pending(self, session_id: str, trusted_customer_id: str) -> AgentResult:
        """Resume only an incomplete saved graph using LangGraph's supported continuation."""
        self._ensure_open()
        record, agent, _ = self._authorized_agent(session_id, trusted_customer_id)
        snapshot = agent.graph.get_state({"configurable": {"thread_id": record.thread_id, "checkpoint_ns": ""}})
        if (snapshot.next and snapshot.values and snapshot.values.get("case_status") == "awaiting_approval"
                and snapshot.values.get("approval_status") == "pending"):
            raise PendingReviewError("A supervisor decision is required before this workflow can resume.")
        try:
            output = agent.resume_pending(thread_id=record.thread_id)
        except sqlite3.Error as exc:
            raise CheckpointStorageError("Persistent graph state could not be resumed.") from exc
        self.sessions.update_status(session_id, trusted_customer_id, output.case_status)
        return output

    def resume_approval(self, approval_id: str, supervisor: SupervisorContext, *, decision=None) -> AgentResult:
        """Resume only the matching saved interrupt after an authorized durable decision."""
        self._ensure_open()
        request = self.approvals.get(approval_id, supervisor)
        with thread_lock(self.checkpoints.path, request.thread_id):
            return self._resume_locked(approval_id, supervisor, decision)

    def _resume_locked(self, approval_id, supervisor, decision):
        request = self.approvals.get(approval_id, supervisor)
        if decision is not None:
            if request.approval_status != "pending":
                raise ValueError("Request is no longer pending.")
        elif request.approval_status not in {"approved", "rejected", "expired", "cancelled"}:
            raise PendingReviewError("A durable supervisor approval or rejection is required before resume.")
        record = self.sessions.get_session(request.session_id, request.customer_id)
        if (record.thread_id != request.thread_id or record.case_id != request.case_id
                or record.customer_id.startswith("guest_")
                or (record.order_id and record.order_id != request.order_id)):
            raise PermissionError("Approval does not match its owned session thread and case")
        record, agent, run_config = self._authorized_agent(request.session_id, request.customer_id)
        snapshot = agent.graph.get_state(run_config)
        saved = snapshot.values or {}
        if saved.get("approval_id") != approval_id or saved.get("case_id") != request.case_id:
            raise PermissionError("Saved graph is not waiting for this approval")
        if decision is not None:
            if "human_approval" not in snapshot.next:
                raise ValueError("Approval checkpoint is not ready.")
            request = self.approvals.decide(approval_id, decision, supervisor)
        if not snapshot.next:
            return agent._result(saved)
        expected_interrupt = "human_approval" in snapshot.next
        resumable_continuation = any(node in snapshot.next for node in {
            "validate_approval_decision", "execute_approved_refund", "reject_refund"})
        if not expected_interrupt and not resumable_continuation:
            raise PendingReviewError("Saved workflow is not paused at the expected human approval node")
        if "execute_approved_refund" in snapshot.next and request.approval_status != "approved":
            raise PermissionError("Only a durable approval can resume refund execution")
        if "reject_refund" in snapshot.next and request.approval_status != "rejected":
            raise PermissionError("Saved rejection route does not match the durable decision")
        self.approvals.record_event(approval_id=approval_id, action="approval_workflow_resumed",
                                    outcome=request.approval_status)
        try:
            if expected_interrupt:
                output = invoke_graph(agent.graph, Command(resume={"approval_id": approval_id}),
                                      run_config, agent.context, "approval_resume")
            else:
                # Recovery after an approved decision may resume a saved downstream
                # node if a prior process stopped during checkpoint persistence.
                output = invoke_graph(agent.graph, None, run_config, agent.context, "approval_recovery")
        except sqlite3.Error as exc:
            raise CheckpointStorageError("Approval workflow could not be resumed safely.") from exc
        self.sessions.update_status(record.session_id, record.customer_id, output.get("case_status", "failed"))
        return agent._result(output)

    def _snapshot(self, session_id: str, trusted_customer_id: str):
        record, agent, run_config = self._authorized_agent(session_id, trusted_customer_id)
        try:
            snapshot = agent.graph.get_state(run_config)
        except sqlite3.Error as exc:
            raise CheckpointStorageError("Persistent conversation state is unavailable.") from exc
        return record, agent, snapshot

    def get_state_summary(self, session_id: str, trusted_customer_id: str) -> dict:
        """Return a dashboard-safe summary, never raw prompts or checkpoint contents."""
        record, _, snapshot = self._snapshot(session_id, trusted_customer_id)
        state = snapshot.values or {}
        messages = state.get("messages", [])
        ticket_ids = self._ticket_ids(state)
        current_case = state.get("case_id") == record.case_id
        ticket_status = None
        if current_case and state.get("complaint_type") == "ticket_status":
            for result in state.get("last_tool_results", []):
                if result.get("tool_name") == "get_support_ticket" and result.get("success"):
                    ticket_status = (result.get("data") or {}).get("ticket_status")
        review = bool(state.get("approval_required", state.get("requires_human_review", False))) if current_case else False
        return {
            "session_id": record.session_id,
            "case_id": record.case_id,
            "case_status": state.get("case_status", "new") if current_case else "new",
            "complaint_type": state.get("complaint_type", "unknown") if current_case else "unknown",
            "sentiment": state.get("sentiment", "neutral") if current_case else "neutral",
            "urgency": state.get("urgency", "normal") if current_case else "normal",
            "message_count": sum(1 for item in messages if getattr(item, "type", None) in {"human", "ai"} and not getattr(item, "tool_calls", None)),
            "requires_human_review": review,
            "approval_required": review,
            "approval_status": state.get("approval_status", "not_required") if current_case else "not_required",
            "pending_action": state.get("pending_action") if current_case else None,
            "ticket_ids": ticket_ids,
            "ticket_status": ticket_status,
            "incomplete_workflow": bool(snapshot.next),
            "tool_execution_count": state.get("tool_execution_count", 0) if current_case else 0,
            "retry_count": state.get("retry_count", 0) if current_case else 0,
            "updated_at": record.updated_at,
        }

    def get_messages(self, session_id: str, trusted_customer_id: str, *, limit: Optional[int] = None) -> list[dict]:
        """Return customer and final assistant messages, omitting prompts and tool payloads."""
        _, _, snapshot = self._snapshot(session_id, trusted_customer_id)
        state = snapshot.values or {}
        maximum = limit or self.configuration.max_conversation_messages
        if not 1 <= maximum <= 400:
            raise ValueError("limit must be between 1 and 400")
        visible = []
        for item in state.get("messages", []):
            kind = getattr(item, "type", None)
            if kind not in {"human", "ai"} or getattr(item, "tool_calls", None):
                continue
            content = getattr(item, "content", "")
            if not isinstance(content, str):
                content = "[structured message omitted]"
            visible.append({"role": "customer" if kind == "human" else "assistant", "content": content})
        return visible[-maximum:]

    def get_case_status(self, session_id: str, trusted_customer_id: str) -> str:
        return self.get_state_summary(session_id, trusted_customer_id)["case_status"]

    def get_execution_summary(self, session_id: str, trusted_customer_id: str) -> dict:
        """Return current-turn, sanitized execution records from the checkpoint."""
        _, _, snapshot = self._snapshot(session_id, trusted_customer_id)
        state = snapshot.values or {}
        return {
            "complaint_type": state.get("complaint_type", "unknown"),
            "sentiment": state.get("sentiment", "neutral"),
            "urgency": state.get("urgency", "normal"),
            "case_status": state.get("case_status", "new"),
            "requires_human_review": bool(state.get("requires_human_review", False)),
            "tool_results": state.get("tool_results", [])[state.get("tool_result_start", 0):],
            "events": state.get("events", [])[state.get("event_start", 0):],
            "recovery_events": state.get("recovery_events", [])[state.get("recovery_start", 0):],
            "total_model_attempts": state.get("total_model_attempts", 0),
            "total_tool_attempts": state.get("total_tool_attempts", 0),
            "fallbacks_used": state.get("fallbacks_used", 0),
            "active_model": state.get("active_model"),
            "retry_count": state.get("retry_count", 0),
            "ticket_id": state.get("ticket_id"),
            "approval_status": state.get("approval_status", "not_required"),
            "action_execution_status": state.get("action_execution_status", "not_started"),
            "refund_id": state.get("refund_id"),
            "incomplete_workflow": bool(snapshot.next),
        }

    def get_ticket_references(self, session_id: str, trusted_customer_id: str) -> list[str]:
        _, _, snapshot = self._snapshot(session_id, trusted_customer_id)
        return self._ticket_ids(snapshot.values or {})

    def get_checkpoint_history(self, session_id: str, trusted_customer_id: str, *, limit: int = 20) -> list[dict]:
        record = self.sessions.get_session(session_id, trusted_customer_id)
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        run_config = {"configurable": {"thread_id": record.thread_id, "checkpoint_ns": ""}}
        safe = []
        try:
            checkpoints = list(self.checkpoints.saver.list(run_config, limit=limit))
        except sqlite3.Error as exc:
            raise CheckpointStorageError("Checkpoint history is unavailable.") from exc
        for checkpoint in checkpoints:
            config = checkpoint.config.get("configurable", {})
            parent = checkpoint.parent_config or {}
            metadata = checkpoint.metadata or {}
            safe.append({"checkpoint_id": config.get("checkpoint_id"),
                         "parent_checkpoint_id": parent.get("configurable", {}).get("checkpoint_id"),
                         "created_at": checkpoint.checkpoint.get("ts"),
                         "source": metadata.get("source"), "step": metadata.get("step")})
        return safe

    @staticmethod
    def _ticket_ids(state) -> list[str]:
        found = []
        direct = state.get("ticket_id")
        if direct:
            found.append(direct)
        for item in state.get("tool_results", []):
            if item.get("success") and isinstance(item.get("data"), dict) and item["data"].get("ticket_id"):
                found.append(item["data"]["ticket_id"])
        return list(dict.fromkeys(found))

    def close(self):
        if not self._closed:
            self.sessions.close()
            self.checkpoints.close()
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
