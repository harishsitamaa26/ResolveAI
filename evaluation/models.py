"""Use the existing demo model or the actual gateway with a shared call cap."""
from dataclasses import dataclass
from unittest.mock import patch

import httpx
from langchain_core.messages import AIMessage
from openai import APITimeoutError, AuthenticationError

from agents.demo_models import MockSupportLLM
from services import llm_service
from services.retry_service import ExecutionBudgetExceeded


@dataclass
class Budget:
    remaining: int


class Controlled(MockSupportLLM):
    def __init__(self, fault):
        self.fault = fault
        self.count = 0

    def classify_complaint(self, messages, schema):
        self.count += 1
        if self.fault == "malformed" and self.count == 1:
            return {}
        return super().classify_complaint(messages, schema)

    def invoke_agent(self, messages, tools):
        self.count += 1
        # Exercise a hostile tool request through the real guest allowlist.
        if self.fault == "guest" and messages[-1].type == "human":
            return AIMessage(
                content="",
                tool_calls=[dict(name="get_order_status", args={"order_id": "ORD1001"}, id="denied")],
            )
        return super().invoke_agent(messages, tools)


class Gateway:
    def __init__(self, config, budget):
        self.config, self.budget = config, budget
        self.count = 0

    def _invoke(self, messages, runtime, **binding):
        callback = runtime["on_event"]

        def record(event):
            if event["event"] == "attempt_started":
                if self.budget.remaining <= 0:
                    raise ExecutionBudgetExceeded("Evaluation request cap")
                self.budget.remaining -= 1
                self.count += 1
            callback(event)

        runtime["on_event"] = record
        runtime["max_attempts"] = min(runtime["max_attempts"], self.budget.remaining)
        return llm_service.invoke_bound_with_fallback(
            messages, configuration=self.config, **binding, **runtime
        )

    def classify_complaint(self, messages, schema, **runtime):
        return self._invoke(messages, runtime, response_schema=schema)

    def invoke_agent(self, messages, tools, **runtime):
        return self._invoke(messages, runtime, tools=tools)


def inject_provider(fault, config):
    """Replace only model transport. Retry and fallback decisions remain real."""
    mock = MockSupportLLM()

    class Transport:
        def __init__(self, model, configuration):
            self.model = model

        def with_structured_output(self, schema):
            self.schema = schema
            return self

        def bind_tools(self, tools, **kwargs):
            self.tools = tools
            return self

        def invoke(self, messages):
            request = httpx.Request("POST", "https://example.invalid")
            if fault == "auth":
                raise AuthenticationError(
                    "Fixture", response=httpx.Response(401, request=request), body={}
                )
            if fault == "outage" or (self.model == config.primary_model and hasattr(self, "schema")):
                raise APITimeoutError(request=request)
            if hasattr(self, "schema"):
                return mock.classify_complaint(messages, self.schema)
            return mock.invoke_agent(messages, self.tools)

    return patch.object(llm_service, "create_chat_model", Transport)
