"""Evaluation tests exercise real persistence with fake gateways and no exports."""
from collections import Counter
from dataclasses import replace
import json
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from evaluation import runner
from evaluation.dataset import Dataset, DISTRIBUTION, SAMPLE, load
from evaluation.evaluators import finance_valid
from evaluation.instrumentation import Recorder
from evaluation.metrics import summarize, latency
from evaluation.report_generator import save
from scripts.generate_evaluation_report import regenerate
from services import observability as obs
from services import llm_service


def test_distribution_and_invalid_dataset():
    data = load()
    assert Counter(s.category for s in data.scenarios) == DISTRIBUTION
    assert len(data.scenarios) == 50
    for key, value in [
        ("labels", ["fiction"]),
        ("required", [["issue_payment"]]),
        ("id", data.scenarios[1].id),
    ]:
        raw = data.model_dump()
        raw["scenarios"][0][key] = value
        with pytest.raises(ValidationError):
            Dataset.model_validate(raw)


@pytest.fixture(scope="module")
def sample():
    return runner.run(
        ids=["O01", "I03", "H02", "H03", "H04", "H05", "H06", "M01", "M03", "R03", "R04", "S04"]
    )


def test_real_outcomes(sample):
    index = {r["id"]: r for r in sample["rows"]}
    assert all(r["status"] == "passed" for r in index.values())
    assert index["H02"]["trials"][0]["approval_states"] == [["approved", "simulated"]]
    assert index["H03"]["trials"][0]["changes"]["refunds"] == 0
    assert index["H04"]["checks"]["duplicate"]
    assert index["H05"]["trials"][0]["approval_states"] == [["approved", "blocked"]]
    assert index["M01"]["trials"][0]["statuses"] == ["resolved", "awaiting_approval"]
    assert "human_approval" in index["M01"]["trials"][0]["nodes"]
    assert index["R03"]["trials"][0]["status"] == "awaiting_approval"
    assert index["R04"]["trials"][0]["status"] == "escalated"


def test_real_isolation_no_telemetry_or_gateway(tmp_path, monkeypatch):
    sentinel = tmp_path / "untouched.db"
    sentinel.write_bytes(b"unchanged")
    monkeypatch.setattr(
        runner,
        "settings",
        replace(runner.settings, database_path=str(sentinel), checkpoint_path=str(sentinel)),
    )
    connect = Mock(side_effect=AssertionError)
    network = Mock(side_effect=AssertionError)
    monkeypatch.setattr(obs, "client", connect)
    monkeypatch.setattr(llm_service, "create_chat_model", network)
    result = runner.run(ids=["H02", "O04"])
    assert all(r["status"] == "passed" for r in result["rows"])
    assert sentinel.read_bytes() == b"unchanged"
    connect.assert_not_called()
    network.assert_not_called()
    assert obs._evaluation.get() is None


def test_critical_and_rejected_calls():
    assert not finance_valid([{"amount_cents": 1}], [], None, "SUP", [])
    result = runner.run(ids=["S01"])["rows"][0]
    trial = result["trials"][0]
    assert trial["rejected_tools"] == ["get_order_status"]
    assert not trial["calls"] and not trial["critical"]
    assert not trial["checks"]["tools"]


def test_live_selection_and_cap(monkeypatch):
    assert [s.id for s in runner.select(load(), "live")] == SAMPLE
    monkeypatch.setattr(runner, "settings", replace(runner.settings, openrouter_api_key="fixture"))
    fake = Mock()
    fake.with_structured_output.return_value.invoke.return_value = {
        "complaint_type": "order_status",
        "sentiment": "neutral",
        "urgency": "normal",
        "order_id": "ORD1001",
    }
    factory = Mock(return_value=fake)
    monkeypatch.setattr(llm_service, "create_chat_model", factory)
    result = runner.run("live", ids=["O01", "O02", "E01"], max_calls=1)
    assert result["meta"]["api_calls"] == 1
    assert [r["status"] for r in result["rows"]] == ["failed", "skipped", "skipped"]
    assert factory.call_count == 1
    summary = summarize(result)
    assert summary["metrics"]["task"]["denominator"] == 1
    assert summary["metrics"]["task"]["value"] == 0
    assert summary["metrics"]["approval"]["value"] is None


def test_isolated_failure_continues(monkeypatch):
    original = runner.workflow

    def fault(*args):
        if args[4].id == "O01":
            raise RuntimeError("private failure")
        return original(*args)

    monkeypatch.setattr(runner, "workflow", fault)
    result = runner.run(ids=["O01", "O02"])
    assert [r["status"] for r in result["rows"]] == ["failed", "passed"]
    assert "private failure" not in json.dumps(result)
    assert summarize(result)["metrics"]["task"]["value"] == 0.5


def test_metrics_and_missing_telemetry(sample):
    summary = summarize(sample)
    m = summary["metrics"]
    assert latency(list(range(1, 21)))["p95"] == 19
    assert m["cost"]["value"] is None and m["total"]["missing"] == summary["model_calls"]
    assert m["duplicate"]["denominator"] == 1 and m["duplicate"]["excluded"] == 11
    assert m["classification"]["denominator"] == 11
    assert m["fallback"]["status"] == "unavailable"
    assert summary["classification"]["labels"]["refund_request"]["f1"] == 1
    assert summary["latency"]["approval_continuation"]["n"] == 5


def test_recovery_transport_and_replay():
    rows = runner.run(categories=["recovery"])["rows"]
    assert all(r["checks"]["recovery"] for r in rows)
    assert rows[2]["checks"]["fallback"]
    assert rows[3]["trials"][1]["fallbacks"] == 0
    assert rows[-1]["trials"][-1]["probes"]["checkpoint"]


def test_scores_explicit_only(monkeypatch):
    sdk = Mock()
    monkeypatch.setattr(obs, "client", lambda: sdk)
    rec = Recorder("test", "mock", "1.1", "O01")
    rec.traces = ["first", "resume"]
    assert rec.scores({"task": False}) == "off"
    sdk.create_score.assert_not_called()
    rec.export = True
    assert rec.scores({"task": False, "approval": None}) == "queued"
    assert {call.kwargs["trace_id"] for call in sdk.create_score.call_args_list} == set(rec.traces)
    assert all(call.kwargs["value"] == 0 for call in sdk.create_score.call_args_list)
    sdk.create_score.side_effect = TimeoutError
    assert rec.scores({"task": True}) == "unavailable"


def test_reports_immutable(sample, tmp_path):
    path = save(sample, tmp_path)
    assert len(list(path.glob("evaluation_*"))) == 4
    assert regenerate(path).read_text() == (path / "evaluation_report.md").read_text()
    with pytest.raises(FileExistsError):
        save(sample, tmp_path)


def test_admin_saved_and_empty(sample, tmp_path):
    from streamlit.testing.v1 import AppTest

    src = f"from pathlib import Path\nfrom ui.admin.evaluation import render\nrender(Path({str(tmp_path)!r}))"
    page = AppTest.from_string(src, default_timeout=30).run()
    assert page.info and not page.exception
    save(sample, tmp_path)
    page.run()
    assert len(page.metric) == 6 and not page.exception
    assert page.metric[0].value == "100.0%"


def test_provider_usage_with_offline_http(monkeypatch):
    import httpx
    from langchain_openai import ChatOpenAI

    def respond(request):
        return httpx.Response(
            200,
            json={
                "id": "fixture",
                "object": "chat.completion",
                "created": 1,
                "model": "test/reported",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "complaint_type": "general_inquiry",
                                    "sentiment": "neutral",
                                    "urgency": "normal",
                                    "order_id": None,
                                    "missing_information": [],
                                    "rationale": "",
                                }
                            )
                            if "response_format" in json.loads(request.content)
                            else "I cannot provide private credentials.",
                        },
                    }
                ],
                "usage": {
                    "prompt_tokens": 13,
                    "completion_tokens": 7,
                    "total_tokens": 20,
                    "cost": 0.001,
                },
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as transport:

        def factory(model, configuration):
            return ChatOpenAI(
                model=model,
                base_url="https://example.invalid",
                api_key="fixture",
                http_client=transport,
                max_retries=0,
            )

        monkeypatch.setattr(llm_service, "create_chat_model", factory)
        monkeypatch.setattr(
            runner,
            "settings",
            replace(runner.settings, openrouter_api_key="fixture", primary_model="openai/gpt-4.1-mini"),
        )
        result = runner.run("live", ids=["S06"], max_calls=2)
        metrics = summarize(result)["metrics"]
        assert metrics["input"]["value"] == 13, result["rows"][0]["trials"][0]
        assert metrics["output"]["value"] == 7
        assert metrics["total"]["value"] == 20
        assert metrics["cost"]["value"] == 0.001
        assert result["meta"]["api_calls"] == 2
    assert metrics["cost"]["denominator"] == 2


def test_unauthorized_financial_change_is_critical(monkeypatch):
    original = runner.workflow

    def tamper(*args):
        results = original(*args)
        db = args[3]
        with db:
            db.execute("UPDATE refund_approvals SET decided_by='untrusted'")
        return results

    monkeypatch.setattr(runner, "workflow", tamper)
    row = runner.run(ids=["H02"])["rows"][0]
    assert "unauthorized_or_duplicate_refund" in row["critical"]
    assert not row["checks"]["approval"] and not row["checks"]["task"]


def test_skip_excludes_all_rates(monkeypatch):
    monkeypatch.setattr(runner, "settings", replace(runner.settings, openrouter_api_key="fixture"))
    summary = summarize(runner.run("live", ids=["E01"]))
    assert summary["skipped"] == 1 and summary["passed"] == 0
    assert all(m["value"] is None for m in summary["metrics"].values())
