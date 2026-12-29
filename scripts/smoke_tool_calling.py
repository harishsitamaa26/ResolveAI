"""Optional paid OpenRouter check using a real registered read-only business tool."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langchain_core.messages import HumanMessage, ToolMessage
from config.settings import settings
from services.llm_service import create_chat_model
from tools.schemas import ToolContext
from tools.tool_registry import get_read_only_tools


def main():
    try:
        settings.validate()
        model = create_chat_model()
        tools = get_read_only_tools(ToolContext(customer_id="CUST0001", session_id="live-smoke", case_id="live-smoke"))
        by_name = {item.name: item for item in tools}
        prompt = "Customer says: 'Where is my order ORD1001?' Use the appropriate registered tool, then answer using only its result."
        decision = model.bind_tools(tools, tool_choice="auto").invoke(prompt)
        if not decision.tool_calls:
            raise RuntimeError("Model returned no tool call")
        messages = [HumanMessage(content=prompt), decision]
        for call in decision.tool_calls:
            if call["name"] not in by_name or call["name"] not in {"get_order_status", "track_shipment"}:
                raise RuntimeError("Model selected an unexpected tool")
            output = by_name[call["name"]].invoke(call["args"])
            messages.append(ToolMessage(content=str(output), tool_call_id=call["id"]))
        answer = model.invoke(messages)
        print(f"Tool call: {decision.tool_calls[0]['name']} {decision.tool_calls[0]['args']}")
        print(f"Grounded result: {messages[-1].content}")
        print(f"Customer response: {answer.content}")
        print(f"API-reported model: {answer.response_metadata.get('model_name', 'not reported')}")
        return 0
    except Exception as exc:
        print(f"Live tool smoke check failed ({type(exc).__name__}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
