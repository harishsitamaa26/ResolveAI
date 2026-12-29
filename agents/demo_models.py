"""Deterministic, local model substitute for the no-credit terminal demo."""
import json
import re
from langchain_core.messages import AIMessage
from agents.schemas import ComplaintTriage


class MockSupportLLM:
    """A small mock that reacts to complaint text and prior tool observations."""
    def classify_complaint(self, messages, schema):
        complaint = str(messages[-1].content)
        history = " ".join(str(getattr(message, "content", "")) for message in messages)
        lowered = complaint.lower()
        if "fraud" in lowered or "unauthorized" in lowered or "unauthorised" in lowered:
            kind = "fraud_sensitive"
        elif "refund" in lowered:
            kind = "refund_request"
        elif "damaged" in lowered or "defect" in lowered:
            kind = "damaged_product"
        elif "lost" in lowered:
            kind = "lost_shipment"
        elif "late" in lowered or "where is" in lowered or "delivery" in lowered:
            kind = "delivery_delay"
        else:
            kind = "general_inquiry"
        order = re.search(r"\bORD\d+\b", complaint, re.IGNORECASE)
        if order is None and kind in {"refund_request", "lost_shipment", "delivery_delay", "damaged_product"}:
            order = re.search(r"\bORD\d+\b", history, re.IGNORECASE)
        missing = ["order_id"] if kind in {"refund_request", "lost_shipment", "delivery_delay", "damaged_product"} and not order else []
        return ComplaintTriage(complaint_type=kind, sentiment="negative" if "angry" in lowered else "neutral",
                               urgency="normal", order_id=order.group(0).upper() if order else None,
                               missing_information=missing)

    def invoke_agent(self, messages, tools):
        last_human = max((index for index, message in enumerate(messages) if getattr(message, "type", None) == "human"), default=-1)
        current_complaint = str(messages[last_human].content).lower() if last_human >= 0 else ""
        observations = [message for message in messages[last_human + 1:] if getattr(message, "type", "") == "tool"]
        history = " ".join(str(getattr(message, "content", "")) for message in messages)
        match = re.search(r"\bORD\d+\b", history, re.IGNORECASE)
        if {tool.name for tool in tools} == {"search_company_policy"}:
            if not observations:
                category = next((c for c in ("refund", "replacement", "cancellation")
                                 if c in current_complaint), "delivery_delay")
                return AIMessage(content="", tool_calls=[{"name": "search_company_policy",
                                 "args": {"category": category}, "id": "mock-policy", "type": "tool_call"}])
            return AIMessage(content=str(json.loads(observations[-1].content)["data"]["rules"]))
        if not observations:
            if "refund" in current_complaint:
                return AIMessage(content="", tool_calls=[{"name": "check_refund_eligibility", "args": {"order_id": match.group(0).upper() if match else ""}, "id": "mock-refund-check", "type": "tool_call"}])
            if "damaged" in current_complaint or "defect" in current_complaint:
                return AIMessage(content="", tool_calls=[{"name": "check_replacement_eligibility", "args": {"order_id": match.group(0).upper() if match else "", "complaint_category": "damaged_product"}, "id": "mock-replacement-check", "type": "tool_call"}])
            if not any(term in current_complaint for term in ("where", "order", "shipment", "delivery", "lost")):
                return AIMessage(content="I can help with that general question. Please tell me what you need help with.")
            if match:
                return AIMessage(content="", tool_calls=[{"name": "get_order_status", "args": {"order_id": match.group(0).upper()}, "id": "mock-order-1", "type": "tool_call"}])
            return AIMessage(content="I can help with that. Please share your order ID so I can check the account.")
        last = observations[-1]
        try:
            result = json.loads(last.content)
        except (TypeError, json.JSONDecodeError):
            result = {}
        if last.name == "get_order_status" and result.get("success"):
            return AIMessage(content="", tool_calls=[{"name": "track_shipment", "args": {"order_id": result["data"]["order_id"]}, "id": "mock-shipment-2", "type": "tool_call"}])
        if last.name == "track_shipment" and result.get("success"):
            data = result["data"]
            if data.get("shipment_status") == "lost":
                return AIMessage(content="", tool_calls=[{"name": "escalate_to_human", "args": {"reason": "Carrier status reports the shipment as lost; human review is needed.", "priority": "high", "order_id": match.group(0).upper() if match else None}, "id": "mock-lost-escalation", "type": "tool_call"}])
            return AIMessage(content=f"The carrier is {data['carrier']}. The latest shipment status is {data['shipment_status']}, with estimated delivery {data['estimated_delivery']}.")
        if last.name == "check_refund_eligibility" and result.get("success"):
            return AIMessage(content="I checked the current refund eligibility rules and need a human reviewer to confirm the next step.")
        if last.name == "check_replacement_eligibility" and result.get("success"):
            return AIMessage(content="I checked the current replacement rules. A human reviewer will confirm the next step.")
        return AIMessage(content="I could not verify the order or shipment. Please check the order ID and send it again.")
