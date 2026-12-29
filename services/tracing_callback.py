"""Langfuse 3.7 callback adapter. Only project approved fields into spans."""
import json
from services.model_usage import _model, _usage

from langfuse.langchain import CallbackHandler
from langgraph.errors import GraphInterrupt

from services.error_handler import POLICIES, TOOL_ERROR_CATEGORIES, classify_exception
from tools.tool_registry import READ_ONLY_NAMES, WRITE_NAMES

_TOOLS = READ_ONLY_NAMES | WRITE_NAMES
_ARGUMENTS = {"order_id", "category", "complaint_category", "description", "priority",
              "sentiment", "ticket_id", "ticket_status", "resolution", "reason"}
_CODES = set(TOOL_ERROR_CATEGORIES) | {p.error_code for p in POLICIES.values()} | {
    "NOT_FOUND", "INVALID_TOOL_RESULT", "APPROVAL_BINDING_INVALID"}
_STATUSES = {"resolved", "awaiting_customer", "awaiting_approval", "escalated", "failed",
             "in_progress", "pending", "approved", "rejected", "expired", "cancelled",
             "invalid", "not_started", "not_required", "simulated", "blocked", "uncertain",
             "processing", "not_needed", "recovered", "exhausted", "not_retryable"}


class SupportCallback(CallbackHandler):
    def __init__(self, public_key, metadata, phase):
        super().__init__(public_key=public_key, update_trace=True)
        self.trace_fields = {**metadata, "phase": phase}
        self.attempt = 1

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, metadata=None, **kwargs):
        name = kwargs.get("name") or "chain"
        fields = {}
        if parent_run_id is None:
            name, fields = "ResolveAI", self.trace_fields
        else:
            step = (metadata or {}).get("langgraph_step")
            if type(step) is int:
                fields["step"] = step
        super().on_chain_start(None, {}, run_id=run_id, parent_run_id=parent_run_id,
                               name=name, metadata=fields)

    def on_chain_end(self, outputs, *, run_id, parent_run_id=None, **kwargs):
        summary = {}
        if isinstance(outputs, dict):
            for key in ("case_status", "approval_status", "action_execution_status", "recovery_status"):
                if isinstance(outputs.get(key), str) and outputs[key] in _STATUSES:
                    summary[key] = outputs[key]
            error = outputs.get("error")
            if isinstance(error, dict):
                summary["error_code"] = error.get("code") if error.get("code") in _CODES else "INTERNAL_ERROR"
            if outputs.get("__interrupt__") or (parent_run_id is None and summary.get("case_status") == "awaiting_approval"):
                summary["interrupted"] = True
        super().on_chain_end(summary, run_id=run_id, parent_run_id=parent_run_id)

    def on_chain_error(self, error, *, run_id, parent_run_id=None, **kwargs):
        if isinstance(error, GraphInterrupt):
            super().on_chain_end({"interrupted": True}, run_id=run_id, parent_run_id=parent_run_id)
        else:
            self._failure(run_id, error, "graph")

    def on_chat_model_start(self, serialized, messages, *, run_id, parent_run_id=None, metadata=None, **kwargs):
        configured = _model((metadata or {}).get("ls_model_name") or
                            (kwargs.get("invocation_params") or {}).get("model"))
        super().on_chat_model_start(None, [], run_id=run_id, parent_run_id=parent_run_id,
                                    name="OpenRouter", invocation_params={}, metadata={"provider": "OpenRouter",
                                    "ls_model_name": configured, "configured_model": configured})

    on_llm_start = on_chat_model_start

    def on_llm_end(self, response, *, run_id, **kwargs):
        # SDK 3.7's default end hooks forward completion text and set zero cost
        # on errors. Detach using the pinned handler's normal context lifecycle.
        generation = self._detach_observation(run_id)
        if generation is not None:
            try:
                generation.update(**_usage(response))
            finally:
                generation.end()

    def _failure(self, run_id, error, operation):
        observation = self._detach_observation(run_id)
        if observation is not None:
            try:
                decision = classify_exception(error, operation=operation)
                observation.update(level="ERROR", status_message=decision.category.value,
                                   metadata={"status": "failed", "error_category": decision.category.value,
                                             "error_code": decision.error_code, "retryable": decision.retryable,
                                             "cost_source": "unknown"})
            finally:
                observation.end()

    def on_llm_error(self, error, *, run_id, **kwargs):
        self._failure(run_id, error, "model")

    def on_tool_error(self, error, *, run_id, **kwargs):
        self._failure(run_id, error, "tool")

    def on_tool_start(self, serialized, input_str, *, run_id, parent_run_id=None, inputs=None, **kwargs):
        name = (serialized or {}).get("name")
        name = name if name in _TOOLS else "tool"
        safe = {key: "[redacted]" for key in _ARGUMENTS if key in (inputs or {})}
        super().on_tool_start({"name": name}, json.dumps(safe, sort_keys=True), run_id=run_id,
                              parent_run_id=parent_run_id, metadata={"attempt": self.attempt})

    def on_tool_end(self, output, *, run_id, **kwargs):
        if isinstance(output, str):
            try:
                output = json.loads(output)
            except ValueError:
                output = {}
        data = output if isinstance(output, dict) else {}
        success = data.get("success") is True
        code = data.get("error_code")
        retryable = data.get("retryable") is True
        summary = {"success": success, "retryable": retryable,
                   "recovery_outcome": ("recovered" if self.attempt > 1 else "succeeded")
                   if success else ("retryable_failure" if retryable else "not_retryable")}
        if not success:
            summary["error_code"] = code if code in _CODES else "INVALID_TOOL_RESULT"
        span = self._detach_observation(run_id)
        if span is not None:
            try:
                span.update(output=summary, metadata=summary, level="DEFAULT" if success else "ERROR",
                            status_message=summary.get("error_code"))
            finally:
                span.end()

    def recovery(self, item):
        operation = item.get("operation")
        if operation not in {"llm.primary", "llm.fallback", "approval.persist_request",
                             "refund.simulated_execute"} and operation not in {"tool." + name for name in _TOOLS}:
            return
        event = item["event"]
        if operation.startswith("tool."):
            self.attempt = item["attempt_number"] if event == "attempt_started" else 1
        if event in {"retry_scheduled", "retry_blocked_deadline", "operation_failed",
                     "fallback_started", "model_succeeded"} or item.get("recovery_outcome") == "recovered":
            fields = {k: item[k] for k in ("operation", "attempt_number", "retry_delay_seconds",
                      "duration_ms", "error_category", "recovery_outcome") if item.get(k) is not None}
            self.client.create_event(name=event, metadata=fields)
