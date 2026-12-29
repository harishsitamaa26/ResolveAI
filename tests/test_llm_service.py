from unittest.mock import Mock, patch

import httpx
import pytest
from openai import APIConnectionError, AuthenticationError

from config.settings import Settings
from services.llm_service import create_chat_model, invoke_with_fallback, invoke_bound_with_fallback


@pytest.fixture
def configured():
    return Settings(
        openrouter_api_key="test-key",
        openrouter_base_url="https://openrouter.ai/api/v1",
        primary_model="mistralai/mistral-small-3.2-24b-instruct",
        fallback_model="openai/gpt-4.1-mini",
        retry_initial_delay_seconds=0.001,
        retry_max_delay_seconds=0.001,
    )


def test_environment_settings_load_and_empty_fallback_disables(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("PRIMARY_MODEL", "mistralai/mistral-small-3.2-24b-instruct")
    monkeypatch.setenv("FALLBACK_MODEL", "")
    result = Settings.from_env()
    assert result.primary_model == "mistralai/mistral-small-3.2-24b-instruct"
    assert result.fallback_model is None


def test_memory_settings_are_typed_and_configurable(monkeypatch):
    monkeypatch.setenv("MEMORY_ENABLED", "false")
    monkeypatch.setenv("CHECKPOINT_PATH", "memory/test-checkpoints.db")
    monkeypatch.setenv("MAX_CONVERSATION_MESSAGES", "64")
    result = Settings.from_env()
    assert result.memory_enabled is False
    assert result.checkpoint_path == "memory/test-checkpoints.db"
    assert result.max_conversation_messages == 64


def test_model_factory_uses_primary_and_bounds_retries(configured):
    with patch("services.llm_service.ChatOpenAI") as constructor:
        create_chat_model(configuration=configured)
    kwargs = constructor.call_args.kwargs
    assert kwargs["model"] == configured.primary_model
    assert kwargs["max_retries"] == 0
    assert kwargs["timeout"] == 60
    assert kwargs["temperature"] == 0
    assert kwargs["api_key"] == "test-key"


def test_empty_fallback_raises_when_explicitly_requested(configured):
    configured = Settings(**{**configured.__dict__, "fallback_model": None})
    with pytest.raises(ValueError, match="No fallback model"):
        create_chat_model(use_fallback=True, configuration=configured)


def test_missing_api_key_is_rejected(configured):
    config = Settings(**{**configured.__dict__, "openrouter_api_key": ""})
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY is required"):
        create_chat_model(configuration=config)


def test_transient_primary_error_invokes_fallback_once(configured):
    primary, fallback = Mock(), Mock()
    primary.invoke.side_effect = APIConnectionError(request=httpx.Request("POST", "https://example.test"))
    fallback.invoke.return_value = "fallback response"
    with patch("services.llm_service.create_chat_model", side_effect=[primary, fallback]) as factory:
        result = invoke_with_fallback("hello", configuration=configured)
    assert result == "fallback response"
    assert factory.call_count == 2
    assert factory.call_args_list[1].kwargs["model"] == configured.fallback_model
    assert primary.invoke.call_count == configured.max_retries + 1
    assert fallback.invoke.call_count == 1


def test_authentication_error_does_not_fallback(configured):
    primary = Mock()
    primary.invoke.side_effect = AuthenticationError(
        message="unauthorized", response=httpx.Response(401, request=httpx.Request("POST", "https://example.test")), body=None
    )
    with patch("services.llm_service.create_chat_model", return_value=primary) as factory:
        with pytest.raises(AuthenticationError):
            invoke_with_fallback("hello", configuration=configured)
    assert factory.call_count == 1
    assert primary.invoke.call_count == 1


def test_bound_tool_configuration_is_reapplied_to_fallback(configured):
    primary, fallback = Mock(), Mock()
    primary_bound, fallback_bound = Mock(), Mock()
    primary.bind_tools.return_value = primary_bound
    fallback.bind_tools.return_value = fallback_bound
    primary_bound.invoke.side_effect = APIConnectionError(request=httpx.Request("POST", "https://example.test"))
    fallback_bound.invoke.return_value = "fallback with tools"
    tools = [Mock(name="order_tool")]
    with patch("services.llm_service.create_chat_model", side_effect=[primary, fallback]):
        result = invoke_bound_with_fallback(["messages"], tools=tools, configuration=configured)
    assert result == "fallback with tools"
    primary.bind_tools.assert_called_once_with(tools, tool_choice="auto")
    fallback.bind_tools.assert_called_once_with(tools, tool_choice="auto")
