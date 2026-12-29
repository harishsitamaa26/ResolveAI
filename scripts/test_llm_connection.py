"""Live OpenRouter generation and tool-calling check. Makes paid API calls."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import tool
from config.settings import settings
from services.llm_service import create_chat_model


@tool
def lookup_order(order_id: str) -> str:
    """Look up a fictional order by its identifier."""
    orders = {
        "ORD-1001": "Order ORD-1001: shipped, expected delivery 2026-12-28.",
        "ORD-1002": "Order ORD-1002: delivered on 2026-12-20.",
    }
    return orders.get(order_id, f"No fictional order found for {order_id}.")


def exercise_model(model_name: str) -> None:
    model = create_chat_model(model=model_name)
    basic = model.invoke("Reply with exactly: ResolveAI connection works")
    print(f"Basic response ({model_name}): {basic.content}")
    print(f"API-reported model: {basic.response_metadata.get('model_name', 'not reported')}")

    prompt = "Use lookup_order for ORD-1001, then tell the customer its status."
    decision = model.bind_tools([lookup_order], tool_choice="auto").invoke(prompt)
    calls = decision.tool_calls
    if not calls:
        raise RuntimeError(f"{model_name} did not return a tool call")
    messages = [HumanMessage(content=prompt), decision]
    for call in calls:
        if call["name"] != lookup_order.name:
            raise RuntimeError(f"Unexpected tool selected: {call['name']}")
        result = lookup_order.invoke(call["args"])
        messages.append(ToolMessage(content=str(result), tool_call_id=call["id"]))
    final = model.invoke(messages)
    print(f"Tool arguments: {calls[0]['args']}")
    print(f"Tool result: {messages[-1].content}")
    print(f"Final response: {final.content}")
    print(f"API-reported model: {final.response_metadata.get('model_name', 'not reported')}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify-fallback", action="store_true", help="also call the configured fallback model")
    args = parser.parse_args()
    try:
        settings.validate()
        exercise_model(settings.primary_model)
        if args.verify_fallback:
            if not settings.fallback_model:
                raise ValueError("FALLBACK_MODEL is empty")
            exercise_model(settings.fallback_model)
    except Exception as exc:
        # Provider exceptions can include request data. Report type only.
        print(f"LLM check failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
