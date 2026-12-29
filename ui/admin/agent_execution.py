"""Translate checkpoint events into customer-visible milestones."""
from html import escape

import streamlit as st

from ui.shared.components import event, status, status_label


TOOLS = {"get_customer_details": "Customer verified", "get_order_status": "Order lookup completed",
         "track_shipment": "Shipment tracking completed", "create_support_ticket": "Support ticket created",
         "escalate_to_human": "Escalation recorded", "check_refund_eligibility": "Refund eligibility checked"}
MODELS = {"mistralai/mistral-small-3.2-24b-instruct": "Mistral Small 3.2",
          "openai/gpt-4.1-mini": "GPT-4.1 Mini"}


def milestones(summary):
    for entry in summary["events"]:
        node, outcome = entry["node"], entry.get("outcome")
        if outcome in {"failed", "invalid", "blocked", "step_limit", "empty_response",
                       "persistence_failed", "binding_failed", "unverified_tool_result",
                       "restricted_claim_blocked", "eligibility_missing", "checkpoint_required"}:
            yield event(f"{status_label(node)} · {status_label(outcome)}", "bad")
        elif node == "triage" and entry.get("complaint_type"):
            yield event("Complaint classified")
        elif node == "execute_tools":
            name = entry["tool_name"]
            if entry.get("success"):
                yield event(TOOLS.get(name, status_label(name) + " completed"))
            else:
                yield event(status_label(name) + " failed", "bad")
        elif node == "validate_resolution" and outcome == "accepted":
            yield event("Resolution validated")
        elif node == "finalize_response" and entry.get("case_status") != "failed":
            yield event("Response generated")
        elif node in {"prepare_refund_approval", "validate_approval_decision",
                      "execute_approved_refund", "reject_refund", "escalate"}:
            yield event(f"{status_label(node)} · {status_label(outcome)}")
    for entry in summary["recovery_events"]:
        if entry.get("event") == "retry_scheduled":
            yield event("Retry scheduled · " + entry["operation"], "retry")
        elif entry.get("event") == "fallback_started":
            model = entry.get("model_identifier") or "fallback"
            yield event("Switching to " + MODELS.get(model, model), "switch")
    if summary["case_status"] == "awaiting_approval":
        yield event("Human approval required", "wait")
    elif summary["requires_human_review"]:
        yield event("Human review required", "wait")
    elif summary["incomplete_workflow"]:
        yield event("Workflow paused", "wait")


def render(summary):
    rows = "".join(milestones(summary)) if summary else ""
    model = summary.get("active_model") if summary else None
    case = summary["case_status"] if summary else "new"
    if not rows:
        rows = '<p>Activity will appear when you send a message.</p>'
    st.html(f"""<section class="ra-activity"><strong>Agent activity</strong>
    <div>Observable execution events</div><article>{rows}</article>
    <footer>Model<b>{escape(MODELS.get(model, model or '—'))}</b>
    Case status{status(case)}</footer></section>""")
