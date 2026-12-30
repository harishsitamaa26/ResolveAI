"""StateGraph node functions. Tool selection is model-driven; safety routing is code-driven."""
import json
import re
import inspect
import time
import uuid
from datetime import datetime, timezone
from services.delivery_rules import damage_report, receipt_check, receipt_reply, tracking_request
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from tools._common import failure
from tools.schemas import ToolContext
from tools.tool_registry import get_approved_tools
from agents.prompts import SUPPORT_SYSTEM_PROMPT, TRIAGE_SYSTEM_PROMPT
from agents.schemas import ComplaintTriage
from services.error_handler import ErrorCategory, classify_exception, classify_tool_result
from services.retry_service import ExecutionBudgetExceeded, RetryDeadlineExceeded, RetryExecutor


TICKET_PATTERN = re.compile(r"\b(?:T-[0-9a-f]{20}|TICK[0-9]{4})\b", re.IGNORECASE)


def _ticket_refs(text):
    """Preserve the case-sensitive SQLite spelling of both ticket formats."""
    return list(dict.fromkeys(
        "T-" + ref[2:].lower() if ref[1] == "-" else ref.upper()
        for ref in TICKET_PATTERN.findall(text)
    ))


MANDATORY_ESCALATION_PATTERNS = (
    r"\bfraud\b", r"\bunauthori[sz]ed (?:charge|transaction|payment|purchase)\b",
    r"\baccount (?:hacked|compromised|taken over)\b", r"\baccount takeover\b",
    r"\b(?:threat|unsafe|safety concern)\b", r"\bcharge (?:is )?not mine\b",
    r"\bdo not recognize (?:this )?(?:charge|transaction)\b", r"\bsomeone used my account\b",
)


def _event(node, **details):
    return {"node": node, **details}


def _text(message):
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False)


def _bounded_messages(messages, maximum):
    """Trim old context in complete tool-call groups so ToolMessages stay paired."""
    blocks = []
    index = 0
    while index < len(messages):
        message = messages[index]
        calls = getattr(message, "tool_calls", [])
        if calls:
            expected = {str(call.get("id")) for call in calls}
            block = [message]
            index += 1
            while index < len(messages) and expected:
                candidate = messages[index]
                if getattr(candidate, "type", None) != "tool" or str(getattr(candidate, "tool_call_id", "")) not in expected:
                    break
                block.append(candidate)
                expected.discard(str(candidate.tool_call_id))
                index += 1
            blocks.append(block)
        else:
            blocks.append([message])
            index += 1
    kept = []
    for block in reversed(blocks):
        if kept and sum(len(item) for item in kept) + len(block) > maximum:
            break
        kept.append(block)
    return [message for block in reversed(kept) for message in block]


def _mandatory_escalation(text):
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in MANDATORY_ESCALATION_PATTERNS)


def _explicit_refund_request(text):
    """Only continue a request for action, never a policy or status lookup."""
    if re.search(r"\b(?:policy|status|track|cancel|not|never|don['’]t|already|how (?:do|can|to))\b", text, re.I):
        return False
    return bool(re.search(
        r"\b(?:request|initiate|process|issue|want|need|would like|like to get|can I get|get me|give me)"
        r"\s+(?:me\s+)?(?:(?:a|my|the)\s+)?(?:(?:full|partial)\s+)?refund\b"
        r"|\b(?:please|can you|could you) refund\b|^refund (?:me|my|this|order|ORD\d+)\b",
        text, re.I))


def _deadline(state):
    raw = state.get("workflow_deadline_at")
    if not raw:
        return None
    try:
        expires = datetime.fromisoformat(raw)
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return time.monotonic() + max(0.0, (expires - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return time.monotonic()


class _ModelOperationError(RuntimeError):
    def __init__(self, original, events):
        super().__init__(str(original))
        self.original = original
        self.events = events


def make_nodes(context: ToolContext, llm_service, config, approved_tools=None):
    scope = ""
    if context.guest:
        scope = (" Guest access. Answer general questions using public policy only. "
                 "For order-specific requests ask the user to send the fictional order number by itself "
                 "to open a separate order chat, or choose Enter order number. Never request personal details. "
                 "Policy categories include refund, cancellation, delivery_delay, lost_shipment and replacement.")
    elif context.order_id:
        scope = f" The only authorized order is {context.order_id}. Use it when no order is specified."
    canonical = {item.name: item for item in get_approved_tools(context)}
    # Callers may select a subset, but cannot replace registered implementations.
    requested_names = set(canonical) if approved_tools is None else {item.name for item in approved_tools}
    tools = [item for name, item in canonical.items() if name in requested_names]
    tool_map = {item.name: item for item in tools}
    retry_executor = RetryExecutor()
    simulated_failures_used = set()

    def call_model(method_name, args, state, operation):
        remaining = config.max_model_attempts - state.get("total_model_attempts", 0)
        if remaining < 1:
            raise ExecutionBudgetExceeded("No model attempts remain in this workflow")
        callback_events = []
        method = getattr(llm_service, method_name)
        kwargs = {"max_attempts": remaining,
                  "max_model_fallbacks": max(0, config.max_model_fallbacks - state.get("fallbacks_used", 0)),
                  "deadline_monotonic": _deadline(state), "session_id": context.session_id,
                  "case_id": context.case_id, "on_event": callback_events.append}
        supports_runtime = any(parameter.kind == inspect.Parameter.VAR_KEYWORD
                               for parameter in inspect.signature(method).parameters.values())
        supports_runtime = supports_runtime or "on_event" in inspect.signature(method).parameters
        if not supports_runtime:
            callback_events.append({"operation": operation, "event": "attempt_started", "attempt_number": 1,
                                    "recovery_outcome": "mocked"})
        try:
            response = method(*args, **(kwargs if supports_runtime else {}))
        except Exception as exc:
            raise _ModelOperationError(exc, callback_events) from exc
        if not supports_runtime:
            callback_events.append({"operation": operation, "event": "model_succeeded", "attempt_number": 1,
                                    "recovery_outcome": "mocked"})
        attempts = sum(1 for event in callback_events if event.get("event") == "attempt_started")
        fallback_count = sum(1 for event in callback_events if event.get("event") == "fallback_started")
        retries = sum(1 for event in callback_events if event.get("event") == "retry_scheduled")
        active = next((event.get("model_identifier") for event in reversed(callback_events)
                       if event.get("event") == "model_succeeded" and event.get("model_identifier")), state.get("active_model"))
        return response, {"total_model_attempts": state.get("total_model_attempts", 0) + attempts,
                          "fallbacks_used": state.get("fallbacks_used", 0) + fallback_count,
                          "active_model": active,
                          "retry_count": state.get("retry_count", 0) + retries,
                          "recovery_events": callback_events,
                          "execution_budget_remaining": {"model_attempts": max(0, remaining - attempts),
                          "tool_executions": max(0, config.max_tool_executions - state.get("total_tool_attempts", 0))}}

    def failed_model_patch(exc, state, operation):
        events = getattr(exc, "events", [])
        original = getattr(exc, "original", exc)
        decision = classify_exception(original, operation=operation)
        info = {"code": decision.error_code, "category": decision.category.value,
                "message": decision.safe_message, "retryable": decision.retryable}
        attempts = sum(1 for event in events if event.get("event") == "attempt_started")
        fallback_count = sum(1 for event in events if event.get("event") == "fallback_started")
        retry_events = sum(1 for event in events if event.get("event") == "retry_scheduled")
        return {"case_status": "failed", "error": info, "last_error_code": decision.error_code,
                "total_model_attempts": state.get("total_model_attempts", 0) + attempts,
                "fallbacks_used": state.get("fallbacks_used", 0) + fallback_count,
                "retry_count": state.get("retry_count", 0) + retry_events,
                "recovery_events": events,
                "failed_operation": operation, "recovery_status": "exhausted" if decision.retryable else "not_retryable",
                "requires_human_review": decision.requires_human_escalation,
                "approval_required": decision.requires_human_escalation,
                "approval_status": "pending" if decision.requires_human_escalation else "not_required",
                "pending_action": "human_review" if decision.requires_human_escalation else None,
                "escalation_reason": decision.safe_message if decision.requires_human_escalation else None}

    def validate_input(state):
        complaint = state.get("complaint", "")
        if not isinstance(complaint, str) or not complaint.strip() or len(complaint) > 4000:
            return {"case_status": "failed", "error": {"code": "INVALID_COMPLAINT", "message": "Enter a complaint between 1 and 4000 characters."},
                    "final_response": "I could not read that complaint. Please submit a non-empty message under 4000 characters.",
                    "session_id": context.session_id, "case_id": context.case_id,
                    "trusted_customer_id": context.customer_id,
                    "events": [_event("validate_input", outcome="invalid")]}
        return {"complaint": complaint.strip(), "session_id": context.session_id,
                "case_id": context.case_id, "trusted_customer_id": context.customer_id,
                "events": [_event("validate_input", outcome="accepted")]}

    def triage(state):
        complaint = state["complaint"]
        if context.guest and (damage_report(complaint) or tracking_request(complaint)) and not _ticket_refs(complaint):
            return {"complaint_type": "damaged_product" if damage_report(complaint) else "order_status",
                    "case_status": "awaiting_customer", "missing_information": ["order_id"],
                    "final_response": "Please send your order number by itself so I can check the delivery records."}
        if context.guest and _explicit_refund_request(complaint):
            return {"complaint_type": "refund_request", "case_status": "awaiting_customer",
                    "missing_information": ["order_id"],
                    "final_response": "Please send your order number by itself so I can check refund eligibility "
                                      "and submit eligible requests for supervisor review.",
                    "events": [_event("triage", complaint_type="refund_request", missing_information=["order_id"])]}
        # The customer portal's status shortcut is an unambiguous read.
        # Keep it on the normal authorized tool path without model classification.
        if (context.order_id and not context.guest and "get_support_ticket" in tool_map
                and re.fullmatch(r"what\s+is\s+the\s+status\s+of\s+ticket\s+"
                                 + TICKET_PATTERN.pattern + r"\s*[?.]?", complaint, re.I)):
            return {"complaint_type": "ticket_status", "order_id": context.order_id, "receipt_order": None,
                    "missing_information": [],
                    "events": [_event("triage", complaint_type="ticket_status",
                                      source="explicit_ticket_query", missing_information=[])]}
        pending = state.get("receipt_order")
        if (pending and not context.guest and not _mandatory_escalation(complaint)
                and not _ticket_refs(complaint) and receipt_reply(complaint)
                and all(x.upper() == pending for x in re.findall(r"\bORD\d+\b", complaint, re.I))):
            decision = receipt_check(context, pending, complaint, pending)
            if decision:
                return {**decision, "events": [_event("triage", outcome="receipt_reply")]}
        model_state = {}
        correction_count = state.get("output_correction_count", 0)
        try:
            while True:
                messages = [SystemMessage(content=TRIAGE_SYSTEM_PROMPT + scope), *_bounded_messages(state.get("messages", []), config.max_conversation_messages)]
                if correction_count:
                    messages.append(SystemMessage(content="Your prior triage output did not match the required fields. Return a valid response using only verified conversation details."))
                try:
                    response, call_state = call_model("classify_complaint", (messages, ComplaintTriage),
                                                      {**state, **model_state}, "llm.triage")
                    call_state["recovery_events"] = model_state.get("recovery_events", []) + call_state["recovery_events"]
                    model_state.update(call_state)
                    model_state["output_correction_count"] = correction_count
                except _ModelOperationError as exc:
                    decision = classify_exception(exc.original, operation="triage")
                    if decision.category != ErrorCategory.INVALID_MODEL_OUTPUT or correction_count >= config.max_output_corrections:
                        raise
                    events = exc.events
                    attempts = sum(1 for event in events if event.get("event") == "attempt_started")
                    fallbacks = sum(1 for event in events if event.get("event") == "fallback_started")
                    model_state.update({"total_model_attempts": state.get("total_model_attempts", 0) + attempts,
                                        "fallbacks_used": state.get("fallbacks_used", 0) + fallbacks,
                                        "recovery_events": events,
                                        "retry_count": state.get("retry_count", 0) + sum(event.get("event") == "retry_scheduled" for event in events)})
                    correction_count += 1
                    state = {**state, **model_state, "output_correction_count": correction_count}
                    continue
                try:
                    classification = response if isinstance(response, ComplaintTriage) else ComplaintTriage.model_validate(response)
                    break
                except Exception:
                    if correction_count >= config.max_output_corrections:
                        raise
                    correction_count += 1
                    state = {**state, **model_state, "output_correction_count": correction_count}
        except Exception as exc:
            patch = failed_model_patch(exc, {**state, **model_state}, "triage")
            return {**model_state, **patch,
                    "output_correction_count": correction_count,
                    "final_response": "I’m unable to verify the details of this request right now. Please try again or contact support.",
                    "events": [_event("triage", outcome="failed", error_code=patch["error"]["code"])]}

        missing = list(classification.missing_information)
        tickets = _ticket_refs(complaint)
        if tickets:
            missing = [field for field in missing if re.sub(r"[\s_-]", "", field.lower())
                       not in {"ticketid", "ticketnumber", "supportticketid", "ticketstatus"}]
        order_id = classification.order_id
        current_ids = list(dict.fromkeys(re.findall(r"\bORD\d+\b", complaint, flags=re.IGNORECASE)))
        if context.order_id:
            if any(value.upper() != context.order_id for value in current_ids):
                return {**model_state, "case_status": "awaiting_customer", "missing_information": ["selected order"],
                        "final_response": "This session covers one order. End the session to enter another order number."}
            current_ids = [context.order_id]
        if len(current_ids) == 1:
            order_id = current_ids[0].upper()
            # These facts come from the customer-scoped order and shipment tools.
            lookup_fields = {"order id", "order status", "current order status",
                             "shipment details", "shipment status", "tracking number",
                             "shipping status", "tracking information", "estimated delivery"}
            missing = [field for field in missing
                       if field.strip().lower().replace("_", " ") not in lookup_fields]
        elif len(current_ids) > 1:
            order_id = None
            missing.append("which_order")
        else:
            refers_back = bool(re.search(r"\b(?:it|that order|that shipment|the order|this order)\b", complaint, re.IGNORECASE))
            if refers_back:
                prior_customer_text = [getattr(message, "content", "") for message in state.get("messages", [])[:-1]
                                       if getattr(message, "type", None) == "human"]
                prior_ids = list(dict.fromkeys(match.upper() for text in prior_customer_text
                                               for match in re.findall(r"\bORD\d+\b", str(text), flags=re.IGNORECASE)))
                if len(prior_ids) == 1:
                    order_id = prior_ids[0]
                elif len(prior_ids) > 1:
                    order_id = None
                    missing.append("which_order")
        order_categories = {"order_status", "delivery_delay", "lost_shipment", "refund_request", "replacement_request", "cancellation_request"}
        if classification.complaint_type in order_categories and not order_id and "which_order" not in missing and "order_id" not in missing:
            missing.append("order_id")
        if context.guest:
            missing = []
            order_id = None
        evidence = _mandatory_escalation(complaint) and not context.guest
        complaint_type = classification.complaint_type
        if tickets and not evidence and re.search(r"\b(status|progress|updates?|track)\b", complaint, re.I):
            if context.guest or len(tickets) > 1 or "which_order" in missing:
                notice = ("Choose Enter order number to check a ticket." if context.guest else
                          "Please check one ticket and order at a time.")
                return {**model_state, "case_status": "awaiting_customer", "final_response": notice,
                        "missing_information": ["single scoped ticket"]}
            # Bind the read to the customer's text, never a model-supplied ticket ID.
            complaint_type = "ticket_status"
            missing = []
        if complaint_type == "fraud_sensitive" and not evidence:
            # Prevent a sentiment-only or unsupported model label from being treated as fraud.
            complaint_type = "unknown"
        if (not evidence and complaint_type != "ticket_status" and not context.guest and order_id
                and (damage_report(complaint) or complaint_type in {"damaged_product", "replacement_request"})):
            decision = receipt_check(context, order_id, complaint, None)
            if decision:
                return {**model_state, **decision, "events": [_event("triage", outcome="verify_receipt")]}
        if (context.order_id and not evidence and not tickets and tracking_request(complaint)
                and not damage_report(complaint) and not _explicit_refund_request(complaint)
                and complaint_type in {"order_status", "delivery_delay", "general_inquiry", "unknown"}):
            complaint_type = "order_status"
            missing = []
        must_escalate = evidence
        if (context.order_id and not must_escalate and not tickets
                and "check_refund_eligibility" in tool_map and _explicit_refund_request(complaint)):
            complaint_type = "refund_request"
            missing = []
        reason = "Sensitive or fraud-related complaint requires human review." if must_escalate else None
        return {**model_state, "receipt_order": None, "complaint_type": complaint_type, "sentiment": classification.sentiment,
                "urgency": classification.urgency, "order_id": order_id,
                "missing_information": missing, "requires_human_review": must_escalate,
                "approval_required": must_escalate, "approval_status": "pending" if must_escalate else "not_required",
                "pending_action": "human_review" if must_escalate else None,
                "escalation_reason": reason,
                "events": [_event("triage", complaint_type=complaint_type,
                                  sentiment=classification.sentiment, urgency=classification.urgency,
                                  missing_information=missing, mandatory_escalation=must_escalate)]}

    def assistant(state):
        if state.get("agent_step_count", 0) >= config.max_agent_steps:
            return {"case_status": "failed", "error": {"code": "MAX_AGENT_STEPS", "message": "The agent reached its step limit."},
                    "events": [_event("assistant", outcome="step_limit")]}
        messages = [SystemMessage(content=SUPPORT_SYSTEM_PROMPT + scope), *_bounded_messages(state.get("messages", []), config.max_conversation_messages)]
        try:
            if (context.order_id and state.get("complaint_type") == "refund_request"
                    and not state.get("last_tool_results") and "check_refund_eligibility" in tool_map
                    and _explicit_refund_request(state["complaint"])):
                model_state = {}
                response = AIMessage(content="", tool_calls=[{
                    "name": "check_refund_eligibility", "args": {"order_id": context.order_id},
                    "id": uuid.uuid4().hex,
                }])
            elif state.get("complaint_type") == "ticket_status":
                model_state = {}
                ticket = _ticket_refs(state["complaint"])[0]
                results = state.get("last_tool_results", [])
                if not results:
                    response = AIMessage(content="", tool_calls=[{
                        "name": "get_support_ticket", "args": {"ticket_id": ticket}, "id": uuid.uuid4().hex,
                    }])
                else:
                    result = results[-1]
                    data = result.get("data", {})
                    if result.get("success") and data.get("ticket_id") == ticket:
                        status = data["ticket_status"].replace("_", " ")
                        response = AIMessage(content=f"Ticket {ticket} is currently {status}.")
                    else:
                        response = AIMessage(content="I couldn’t verify that ticket for this order.")
            else:
                response, model_state = call_model("invoke_agent", (messages, tools), state, "llm.assistant")
            if not isinstance(response, AIMessage):
                response = AIMessage(content=str(getattr(response, "content", response)))
            # A model-suggested damage write must pass the same check even after ambiguous triage.
            if context.order_id and any(
                call["name"] in {"create_support_ticket", "escalate_to_human", "check_replacement_eligibility"}
                and damage_report(" ".join(str(value).replace("_", " ") for value in call["args"].values()))
                for call in response.tool_calls
            ):
                decision = receipt_check(context, context.order_id, state["complaint"], None)
                if decision:
                    return {**model_state, **decision, "events": [_event("assistant", outcome="verify_receipt")]}
            if (context.order_id and state.get("complaint_type") in {"order_status", "delivery_delay"}
                    and tracking_request(state["complaint"]) and not response.tool_calls
                    and "track_shipment" in tool_map and not any(
                        r["tool_name"] == "track_shipment" for r in state.get("tool_results", [])[state["tool_result_start"]:])):
                response = AIMessage(content="", tool_calls=[{
                    "name": "track_shipment", "args": {"order_id": context.order_id}, "id": uuid.uuid4().hex,
                }])
            names = [call.get("name", "") for call in response.tool_calls]
            next_step = state.get("agent_step_count", 0) + 1
            if response.tool_calls and next_step >= config.max_agent_steps:
                return {**model_state, "messages": [response], "agent_step_count": next_step,
                        "case_status": "failed", "error": {"code": "MAX_AGENT_STEPS", "message": "The agent reached its step limit."},
                        "events": [_event("assistant", outcome="step_limit", tool_names=names)]}
            return {**model_state, "messages": [response], "agent_step_count": state.get("agent_step_count", 0) + 1,
                    "proposed_resolution": _text(response) if not response.tool_calls else state.get("proposed_resolution", ""),
                    "events": [_event("assistant", outcome="tool_calls" if names else "response", tool_names=names)]}
        except Exception as exc:
            patch = failed_model_patch(exc, state, "assistant")
            return {**patch, "events": [_event("assistant", outcome="failed", error_code=patch["error"]["code"])]}

    def execute_tools(state):
        ai_message = state["messages"][-1]
        messages = []
        results = []
        failed_counts = dict(state.get("failed_call_counts", {}))
        count = state.get("tool_execution_count", 0)
        repeated = False
        hit_limit = False
        recovery_events = []
        total_attempts = state.get("total_tool_attempts", 0)
        deadline = _deadline(state)
        for call in ai_message.tool_calls:
            name = str(call.get("name", "unknown"))
            args = call.get("args", {})
            call_id = str(call.get("id") or f"invalid-{count}")
            signature = json.dumps({"name": name, "args": args}, sort_keys=True, default=str)
            if count >= config.max_tool_executions or total_attempts >= config.max_tool_executions:
                output = failure(name, "MAX_TOOL_EXECUTIONS", "The tool execution limit was reached.")
                hit_limit = True
            else:
                count += 1
                if name not in tool_map:
                    output = failure(name, "TOOL_NOT_ALLOWED", "This tool is not registered for this agent.")
                elif not isinstance(args, dict):
                    output = failure(name, "INVALID_INPUT", "The supplied arguments are invalid.")
                else:
                    try:
                        if deadline is not None and time.monotonic() >= deadline:
                            raise RetryDeadlineExceeded("Workflow deadline reached before tool execution")
                        def invoke_tool():
                            if (context.demo_transient_tool_failure and name == "get_order_status"
                                    and name not in simulated_failures_used):
                                simulated_failures_used.add(name)
                                return failure(name, "DATABASE_TEMPORARY_FAILURE",
                                               "Controlled mock scenario: temporary database lock.", retryable=True)
                            raw_value = tool_map[name].invoke(args)
                            if isinstance(raw_value, str):
                                try:
                                    return json.loads(raw_value)
                                except json.JSONDecodeError:
                                    return failure(name, "INVALID_TOOL_RESULT", "The tool returned an invalid result.")
                            return raw_value if isinstance(raw_value, dict) else failure(name, "INVALID_TOOL_RESULT", "The tool returned an invalid result.")
                        execution = retry_executor.run(
                            invoke_tool, operation_name=f"tool.{name}",
                            max_retries=min(config.max_tool_retries, max(0, config.max_tool_executions - total_attempts - 1)),
                            retry_on_result=lambda value: isinstance(value, dict) and classify_tool_result(value).retryable,
                            deadline_monotonic=deadline, session_id=context.session_id, case_id=context.case_id)
                        output = execution.value
                        total_attempts += execution.attempts
                        recovery_events.extend(execution.events)
                        if name in simulated_failures_used and not any(event.get("event") == "demo_fault_injected" for event in recovery_events):
                            recovery_events.append({"operation": f"tool.{name}", "event": "demo_fault_injected",
                                                    "error_category": "temporary_database_lock",
                                                    "attempt_number": 1, "recovery_outcome": "mock_only"})
                        if execution.exhausted:
                            output = {**output, "retry_exhausted": True, "attempt_count": execution.attempts,
                                      "error_category": classify_tool_result(output).category.value,
                                      "recovery_outcome": "retry_exhausted"}
                        elif execution.attempts > 1:
                            output = {**output, "attempt_count": execution.attempts,
                                      "recovery_outcome": "recovered"}
                    except Exception as exc:
                        decision = classify_exception(exc, operation=f"tool.{name}")
                        code = "WORKFLOW_DEADLINE_EXCEEDED" if isinstance(exc, RetryDeadlineExceeded) else decision.error_code
                        output = failure(name, code, decision.safe_message, retryable=decision.retryable,
                                         requires_human_review=decision.requires_human_escalation)
                        recovery_events.append({"operation": f"tool.{name}", "event": "operation_failed",
                                                "error_category": decision.category.value,
                                                "attempt_number": 1, "recovery_outcome": "failed"})
            if not output.get("success", False):
                failed_counts[signature] = failed_counts.get(signature, 0) + 1
                if failed_counts[signature] >= config.max_repeated_failed_calls:
                    repeated = True
            results.append(output)
            messages.append(ToolMessage(content=json.dumps(output, sort_keys=True), tool_call_id=call_id, name=name))
        error = None
        case_status = state.get("case_status")
        if repeated:
            error = {"code": "REPEATED_FAILED_TOOL_CALL", "message": "The same unsuccessful tool call repeated; the agent stopped."}
            case_status = "failed"
        elif hit_limit:
            error = {"code": "MAX_TOOL_EXECUTIONS", "message": "The tool execution limit was reached."}
            case_status = "failed"
        events = []
        for call, item in zip(ai_message.tool_calls, results):
            raw_args = call.get("args", {})
            safe_args = ({key: value for key, value in raw_args.items()
                          if key in {"order_id", "ticket_id", "category", "complaint_category", "priority", "ticket_status"}}
                         if isinstance(raw_args, dict) else {})
            events.append(_event("execute_tools", tool_name=item.get("tool_name"), arguments=safe_args,
                                 success=item.get("success"), error_code=item.get("error_code")))
        return {"messages": messages, "tool_results": results, "tool_execution_count": count,
                "total_tool_attempts": total_attempts,
                "recovery_events": recovery_events,
                "recovery_status": "exhausted" if any(r.get("retry_exhausted") for r in results) else ("recovered" if any(r.get("recovery_outcome") == "recovered" for r in results) else state.get("recovery_status", "not_needed")),
                "last_error_code": next((r.get("error_code") for r in results if not r.get("success")), state.get("last_error_code")),
                "failed_operation": next((r.get("tool_name") for r in results if not r.get("success")), state.get("failed_operation")),
                "retry_count": state.get("retry_count", 0) + sum(max(0, r.get("attempt_count", 1) - 1) for r in results),
                "failed_call_counts": failed_counts,
                "requires_human_review": state.get("requires_human_review", False) or any(r.get("requires_human_review") for r in results),
                "approval_required": state.get("approval_required", False) or any(r.get("requires_human_review") for r in results),
                "approval_status": "pending" if state.get("approval_required", False) or any(r.get("requires_human_review") for r in results) else state.get("approval_status", "not_required"),
                "pending_action": "human_review" if state.get("approval_required", False) or any(r.get("requires_human_review") for r in results) else state.get("pending_action"),
                "case_status": case_status, "error": error, "events": events}

    def observe_results(state):
        all_results = state.get("tool_results", [])
        start = state.get("observed_tool_result_count", 0)
        results = all_results[start:]
        ticket_id = state.get("ticket_id")
        # A verified duplicate is a status answer. Leave other review and error paths intact.
        resolution = {}
        for item in results:
            data = item.get("data")
            if not item.get("success") or not isinstance(data, dict):
                continue
            if data.get("ticket_id"):
                ticket_id = data["ticket_id"]
            if (item.get("tool_name") == "check_refund_eligibility"
                    and data.get("refund_state") in {"fully_refunded", "already_requested"}
                    and state.get("case_status") == "in_progress" and not state.get("requires_human_review")):
                resolution = {"case_status": "resolved", "proposed_resolution": data["reason"]}
        if (context.order_id and state.get("case_status") == "in_progress"
                and not state.get("requires_human_review") and tracking_request(state["complaint"])
                and state.get("complaint_type") in {"delivery_delay", "order_status"}):
            for item in results:
                if (item.get("success") and item["tool_name"] == "track_shipment"
                        and item["data"]["shipment_status"] != "lost"):
                    resolution = {"case_status": "resolved", "proposed_resolution": item["data"]["delivery_summary"]}
        return {**resolution, "ticket_id": ticket_id, "last_tool_results": results,
                "observed_tool_result_count": len(all_results),
                "events": [_event("observe_results", outcome="reviewed", result_count=len(results))]}

    def validate_resolution(state):
        response = state.get("proposed_resolution", "").strip()
        if state.get("requires_human_review"):
            return {"escalation_reason": state.get("escalation_reason") or "A business tool requires human review.",
                    "events": [_event("validate_resolution", outcome="escalation_required")]}
        if not response:
            return {"case_status": "failed", "error": {"code": "EMPTY_RESPONSE", "message": "The agent did not produce a response."},
                    "events": [_event("validate_resolution", outcome="empty_response")]}
        # No registered tool can execute these actions, so never let generated text claim completion.
        restricted_claim = re.search(r"\b(?:refund|compensation)\b.{0,40}\b(?:processed|issued|approved|completed|sent)\b|\b(?:processed|issued|approved|completed|sent)\b.{0,40}\b(?:refund|compensation)\b", response, re.IGNORECASE)
        if context.guest and (restricted_claim or any(
                item.get("error_code") == "TOOL_NOT_ALLOWED" for item in state.get("last_tool_results", []))):
            last = state["messages"][-1]
            notice = "Choose Enter order number for help with a specific order."
            return {"messages": [AIMessage(content=notice, id=last.id)], "case_status": "awaiting_customer",
                    "final_response": notice}
        if restricted_claim:
            response = "I can’t complete or approve a refund or compensation. I’m referring this request for human review."
            last = state.get("messages", [])[-1]
            replacement = AIMessage(content=response, id=getattr(last, "id", None))
            return {"messages": [replacement], "proposed_resolution": response, "requires_human_review": True,
                    "approval_required": True, "approval_status": "pending", "pending_action": "human_review",
                    "escalation_reason": "The proposed response included an unauthorized financial-action claim.",
                    "events": [_event("validate_resolution", outcome="restricted_claim_blocked")]}
        latest = state.get("last_tool_results", [])
        if latest and all(not item.get("success") for item in latest):
            retryable = any(item.get("retryable") for item in latest)
            message = ("I’m having trouble verifying the information right now. Please try again later."
                       if retryable else "I couldn’t verify that record. Please check the order or ticket ID and send it again.")
            last = state.get("messages", [])[-1]
            replacement = AIMessage(content=message, id=getattr(last, "id", None))
            return {"messages": [replacement], "case_status": "failed" if retryable else "awaiting_customer", "final_response": message,
                    "events": [_event("validate_resolution", outcome="unverified_tool_result")]}
        for match in re.findall(r"\bT-[a-f0-9]{20}\b", response):
            if match != state.get("ticket_id"):
                response = response.replace(match, "your support ticket")
        return {"proposed_resolution": response, "events": [_event("validate_resolution", outcome="accepted")]}

    def escalate(state):
        reason = state.get("escalation_reason") or "The complaint requires human review."
        args = {"reason": reason, "priority": state.get("urgency", "high"), "order_id": state.get("order_id")}
        tool = tool_map.get("escalate_to_human")
        # A canonical tool may already have verified this turn's escalation.
        verified = next((item for item in state.get("last_tool_results", [])
                         if item.get("tool_name") == "escalate_to_human" and item.get("success")
                         and item.get("data", {}).get("escalation_status") == "escalated"
                         and item["data"].get("ticket_id") == state.get("ticket_id")), None)
        if verified:
            output = verified
        elif tool is None:
            output = failure("escalate_to_human", "TOOL_NOT_ALLOWED", "The escalation tool is unavailable in this approved tool set.")
        else:
            try:
                raw = tool.invoke(args)
                output = json.loads(raw) if isinstance(raw, str) else raw
            except Exception as exc:
                output = failure("escalate_to_human", "ESCALATION_FAILED", f"Escalation persistence failed ({type(exc).__name__}).")
        if output.get("success"):
            ticket_id = output.get("data", {}).get("ticket_id")
            status = output.get("data", {}).get("escalation_status")
            if ticket_id and status == "escalated":
                return {"ticket_id": ticket_id, "case_status": "escalated", "requires_human_review": True,
                        "approval_required": True, "approval_status": "pending", "pending_action": "human_review",
                        "events": [_event("escalate", outcome="persisted", ticket_id=ticket_id)]}
        safe_error = output.get("error_code") or "ESCALATION_FAILED"
        return {"case_status": "failed", "requires_human_review": True, "approval_required": True,
                "approval_status": "pending", "pending_action": "human_review",
                "error": {"code": safe_error, "message": "Human review was required, but its record could not be confirmed."},
                "events": [_event("escalate", outcome="persistence_failed", error_code=safe_error)]}

    def finalize_response(state):
        status = state.get("case_status")
        if status == "failed":
            response = state.get("final_response") or "I could not safely complete this request. Please try again or contact support."
        elif status == "escalated":
            response = "I’ve sent this case to our human support team for review."
            if state.get("ticket_id"):
                response += f" Your ticket ID is {state['ticket_id']}."
        elif status == "awaiting_customer":
            response = state.get("final_response") or "Please provide the missing information so I can continue."
        elif status == "awaiting_approval":
            response = "Your refund request is waiting for supervisor review. No refund has been issued."
        elif state.get("missing_information"):
            status = "awaiting_customer"
            if "which_order" in state["missing_information"]:
                response = "I can help with that. Which order do you mean? Please share its order ID."
            else:
                needed = ", ".join(state["missing_information"])
                response = f"I can help with this. Please provide the missing information: {needed}."
        else:
            status = "resolved"
            response = state.get("proposed_resolution") or "I’ve reviewed your request. Please share any additional details you need help with."
        messages = state.get("messages", [])
        last = messages[-1] if messages else None
        already_saved = (getattr(last, "type", None) == "ai" and not getattr(last, "tool_calls", None)
                         and _text(last) == response)
        update = {"case_status": status, "final_response": response,
                  "events": [_event("finalize_response", case_status=status)]}
        if not already_saved:
            update["messages"] = [AIMessage(content=response,
                                             id=f"final-{state.get('case_id', 'case')}-{len(messages)}")]
        return update

    return {"validate_input": validate_input, "triage": triage, "assistant": assistant,
            "execute_tools": execute_tools, "observe_results": observe_results,
            "validate_resolution": validate_resolution, "escalate": escalate,
            "finalize_response": finalize_response}
