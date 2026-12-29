"""Exercise the installed Langfuse callback and inspect spans before HTTP export."""
from dataclasses import replace
import json
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from langchain_core.callbacks import BaseCallbackHandler
from langchain_openai import ChatOpenAI
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace.export import SpanExportResult

from agents.demo_models import MockSupportLLM
from agents.support_agent import build_support_agent
from config.settings import Settings
from database.seed_data import seed_database
from services import llm_service, observability as obs
from services.approval_service import ApprovalDecision
from tools.schemas import ToolContext

CTX = ToolContext(customer_id="CUST0001", case_id="private-case", session_id="private-session")


@pytest.fixture
def spans(monkeypatch):
    captured = []

    def export(self, batch):
        captured.extend(batch)
        return SpanExportResult.SUCCESS

    monkeypatch.setattr(OTLPSpanExporter, "export", export)
    config = Settings("mock", "https://router.invalid", "mock/primary", "mock/fallback",
                      langfuse_enabled=True, langfuse_public_key=uuid4().hex,
                      langfuse_secret_key=uuid4().hex, langfuse_base_url="https://example.invalid")
    monkeypatch.setattr(obs, "settings", config)
    monkeypatch.setattr(obs, "_initialized", False)
    monkeypatch.setattr(obs, "_client", None)
    monkeypatch.setattr(obs, "_provider", None)
    assert obs.client() is not None
    try:
        yield captured
    finally:
        obs.shutdown()


def test_settings_and_fail_open(monkeypatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "invalid")
    assert not Settings.from_env().langfuse_enabled
    cfg = Settings("private-api", "https://router.invalid", "mock", None, langfuse_enabled=True,
                   langfuse_public_key="private-public", langfuse_secret_key="private-secret",
                   langfuse_base_url="https://example.invalid")
    assert "private" not in repr(cfg)
    assert not obs._configured(replace(cfg, langfuse_secret_key=""))
    assert not obs._configured(replace(cfg, langfuse_base_url="http://example.invalid"))
    monkeypatch.setattr(obs, "settings", cfg)
    monkeypatch.setattr(obs, "_initialized", False)
    monkeypatch.setattr(obs, "_connect", Mock(side_effect=ImportError("unavailable")))
    assert not obs.verify_connection()
    result = build_support_agent(CTX, llm_service=MockSupportLLM()).invoke("Hello")
    assert result.case_status == "resolved"
    obs._connect.assert_called_once()


def test_callback_config_and_no_replay(spans):
    original = {"configurable": {"thread_id": "secret", "checkpoint_ns": ""},
                "callbacks": [BaseCallbackHandler()], "recursion_limit": 57}
    config, handler = obs.traced_config(original, CTX, "initial")
    assert config["configurable"] == original["configurable"]
    assert config["recursion_limit"] == 57
    assert config["callbacks"] == [*original["callbacks"], handler]
    assert len(original["callbacks"]) == 1
    assert obs.traced_config(config, CTX, "initial")[0] is config
    graph = Mock()
    graph.invoke.side_effect = RuntimeError("business error")
    with pytest.raises(RuntimeError):
        obs.invoke_graph(graph, {}, original, CTX, "initial")
    graph.invoke.assert_called_once()
    assert obs._active.get() is None


def test_tool_loop_retry_and_redaction(tmp_path, spans):
    db = tmp_path / "tools.db"
    seed_database(db)
    ctx = CTX.model_copy(update={"database_path": str(db), "demo_transient_tool_failure": True})
    result = build_support_agent(ctx, llm_service=MockSupportLLM()).invoke("Private complaint where is order ORD1001?")
    obs.flush()
    assert result.case_status == "resolved"
    names = [s.name for s in spans]
    assert names.count("ResolveAI") == 1
    assert {"after_assistant", "get_order_status", "track_shipment", "retry_scheduled"} <= set(names)
    tool = next(s for s in spans if s.name == "get_order_status")
    assert tool.end_time >= tool.start_time and tool.parent
    assert tool.attributes["langfuse.observation.metadata.recovery_outcome"] == "recovered"
    assert len({s.context.trace_id for s in spans}) == 1
    for private in ("ORD1001", "CUST0001", "Private complaint", "private-case", "private-session"):
        assert private not in str([s.to_json() for s in spans])


@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_approval_session_and_follow_up(tmp_path, spans, decision):
    from test_human_interrupt import make_app
    app, _, _, supervisor = make_app(tmp_path)
    try:
        session = app.create_conversation("CUST0008")
        pending = app.invoke(session.session_id, "CUST0008", "Please refund ORD1008")
        app.approvals.decide(pending.approval_id, ApprovalDecision(decision=decision, reason="Private note"), supervisor)
        result = app.resume_approval(pending.approval_id, supervisor)
        assert bool(result.refund_id) == (decision == "approved")
        app.invoke(session.session_id, "CUST0008", "Please refund")
    finally:
        app.close()
    obs.flush()
    roots = [s for s in spans if not s.parent]
    assert len(roots) == 4
    assert len({s.attributes["session.id"] for s in roots}) == 1
    assert {s.attributes.get("langfuse.trace.metadata.phase") for s in roots} == {
        "initial", "approval_resume", "follow_up", None}
    assert "interrupted" in str(roots[0].attributes)
    assert "approval.decision" in {s.name for s in roots}
    assert decision in str(roots[1].attributes)
    exported = str([s.to_json() for s in spans])
    for private in (session.thread_id, session.session_id, pending.approval_id, "ORD1008", "Private note"):
        assert private not in exported


def test_openrouter_generations_and_fallback(monkeypatch, spans):
    config = replace(obs.settings, max_retries=0)

    def respond(request):
        model = json.loads(request.content)["model"]
        if model == config.primary_model:
            return httpx.Response(503, json={"error": {"message": "private error"}})
        return httpx.Response(200, json={"id": "mock-id", "model": "mock/reported",
            "object": "chat.completion", "created": 1,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "private answer"},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10, "cost": 0.012}})

    with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
        def model_factory(model, configuration):
            return ChatOpenAI(model=model, base_url=config.openrouter_base_url, api_key="mock",
                              http_client=transport, max_retries=0)

        monkeypatch.setattr(llm_service, "create_chat_model", model_factory)

        class Model(MockSupportLLM):
            def invoke_agent(self, messages, tools):
                return llm_service.invoke_agent(messages, tools, configuration=config)

        result = build_support_agent(CTX, llm_service=Model()).invoke("private question")
        assert result.final_response == "private answer"
    obs.flush()
    assert "fallback_started" in {s.name for s in spans}
    first, second = [s for s in spans if s.name == "OpenRouter"]
    assert first.attributes["langfuse.observation.metadata.error_category"] == "model_unavailable"
    assert "langfuse.observation.cost_details" not in first.attributes
    assert second.attributes["langfuse.observation.metadata.configured_model"] == config.fallback_model
    assert second.attributes["langfuse.observation.model.name"] == "mock/reported"
    assert json.loads(second.attributes["langfuse.observation.usage_details"]) == {"input": 7, "output": 3, "total": 10}
    assert json.loads(second.attributes["langfuse.observation.cost_details"]) == {"total": 0.012}
    assert "private" not in str([s.to_json() for s in spans])


def test_all_registry_tools_have_sanitized_observations(tmp_path, spans):
    from langchain_core.runnables import RunnableLambda
    from tools.tool_registry import get_approved_tools

    db = tmp_path / "registry.db"
    seed_database(db)
    context = CTX.model_copy(update={"database_path": str(db)})
    registry = {tool.name: tool for tool in get_approved_tools(context)}

    def exercise(_):
        for tool in registry.values():
            # Empty arguments exercise both zero-argument reads and schema failures.
            tool.invoke({})
        return {}

    obs.invoke_graph(RunnableLambda(exercise), {}, None, context, "initial")
    obs.flush()
    tools = [s for s in spans if s.attributes.get("langfuse.observation.type") == "tool"]
    assert len(tools) == len(registry) == 11
    assert {s.name for s in tools} == set(registry)
    failed = next(s for s in tools if s.name == "create_support_ticket")
    assert failed.attributes["langfuse.observation.metadata.error_code"] == "INVALID_INPUT"
    assert failed.attributes["langfuse.observation.metadata.retryable"] is False
    assert failed.attributes["langfuse.observation.level"] == "ERROR"


def test_concurrent_sessions_have_separate_trees(spans):
    from concurrent.futures import ThreadPoolExecutor

    def run(index):
        context = CTX.model_copy(update={"session_id": str(index), "case_id": str(index)})
        agent = build_support_agent(context, llm_service=MockSupportLLM())
        return agent.invoke("Hello")

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run, [1, 2]))
    obs.flush()
    roots = [s for s in spans if not s.parent]
    assert len(roots) == 2
    assert {s.attributes["session.id"] for s in roots} == {obs._reference("1"), obs._reference("2")}
    assert len({s.context.trace_id for s in spans}) == 2


def test_absent_and_partial_usage_are_not_filled_in():
    from langchain_core.outputs import LLMResult
    from services.tracing_callback import _usage

    metrics = _usage(LLMResult(generations=[]))
    assert metrics["usage_details"] is metrics["cost_details"] is None
    assert metrics["metadata"]["cost_source"] == "unknown"
    partial = _usage(LLMResult(generations=[], llm_output={"token_usage": {"prompt_tokens": 0}}))
    assert partial["usage_details"] == {"input": 0}


def test_unavailable_client_does_not_interrupt_work(monkeypatch, spans):
    monkeypatch.setattr(obs.client(), "auth_check", Mock(side_effect=TimeoutError()))
    assert not obs.verify_connection()
    monkeypatch.setattr(obs.client(), "flush", Mock(side_effect=TimeoutError()))
    obs.flush()
    from services.tracing_callback import SupportCallback
    monkeypatch.setattr(SupportCallback, "__init__", Mock(side_effect=RuntimeError()))
    assert build_support_agent(CTX, llm_service=MockSupportLLM()).invoke("Hello").case_status == "resolved"


def test_demo_exercises_persistent_graph_and_checks_cloud(spans, monkeypatch):
    from scripts import demo_observability as demo

    monkeypatch.setattr(demo, "configured_client", obs.client)
    monkeypatch.setattr(obs.client(), "get_trace_url", lambda trace_id: None)
    monkeypatch.setattr(demo, "sleep", lambda _: None)

    def captured(trace_id):
        return [{"name": span.name, "traceId": trace_id} for span in spans
                if format(span.context.trace_id, "032x") == trace_id]

    monkeypatch.setattr(demo, "observations", captured)
    assert demo.main() == 0


def test_verification_uses_observations_api(monkeypatch, spans):
    from scripts import verify_langfuse as verify

    monkeypatch.setattr(verify, "settings", obs.settings)
    monkeypatch.setattr(verify, "configured_client", obs.client)
    monkeypatch.setattr(obs.client(), "get_trace_url", lambda trace_id: None)
    response = Mock()
    response.json.return_value = {"data": [{"name": "ResolveAI", "traceId": "demo",
                                             "type": "CHAIN", "startTime": "2026-12-01T00:00:00Z"}]}
    get = Mock(return_value=response)
    monkeypatch.setattr(verify.httpx, "get", get)
    assert verify.main() == 0
    assert get.call_args.args[0].endswith("/api/public/v2/observations")
    assert get.call_args.kwargs["params"]["traceId"] == "demo"
    assert get.call_args.kwargs["params"]["fields"] == "core,basic"


def test_evaluation_links_decision_and_resume_to_scores(spans, monkeypatch):
    from evaluation.runner import run

    scores = Mock()
    monkeypatch.setattr(obs.client(), "create_score", scores)
    case = run(ids=["H02"], export=True)["rows"][0]
    assert case["status"] == "passed"
    roots = [span for span in spans if not span.parent]
    assert len(roots) == 3
    trace_ids = {format(span.context.trace_id, "032x") for span in roots}
    assert set(case["trials"][0]["traces"]) == trace_ids
    assert {item.kwargs["trace_id"] for item in scores.call_args_list} == trace_ids
    assert all(item.kwargs["metadata"]["scenario"] == "H02" for item in scores.call_args_list)
    assert all(s.attributes["langfuse.trace.metadata.scenario"] == "H02" for s in roots)
