"""OpenRouter model service with one centralized retry owner and bounded fallback."""
from typing import Optional

from langchain_openai import ChatOpenAI

from config.settings import Settings, settings
from services.observability import record_recovery
from services.error_handler import classify_exception
from services.retry_service import ExecutionBudgetExceeded, RetryExecutor


def create_chat_model(model: Optional[str] = None, *, use_fallback: bool = False,
                      configuration: Optional[Settings] = None) -> ChatOpenAI:
    """Build a model client with SDK retries disabled; RetryExecutor owns retries."""
    config = (configuration or settings).validate()
    selected = model or (config.fallback_model if use_fallback else config.primary_model)
    if not selected:
        raise ValueError("No fallback model is configured")
    return ChatOpenAI(model=selected, api_key=config.openrouter_api_key,
                      base_url=config.openrouter_base_url, temperature=config.temperature,
                      timeout=config.timeout_seconds, max_retries=0)


def invoke_bound_with_fallback(
    prompt, *, tools=None, response_schema=None, tool_choice="auto",
    configuration: Optional[Settings] = None, invoke_kwargs=None,
    max_attempts: Optional[int] = None, max_model_fallbacks: Optional[int] = None,
    deadline_monotonic: Optional[float] = None, on_event=None,
    session_id: Optional[str] = None, case_id: Optional[str] = None,
):
    """Retry the primary, then make at most one configured-model fallback.

    The OpenAI SDK is configured with zero retries. Each model gets at most
    `LLM_MAX_RETRIES + 1` attempts, subject to the caller's shared workflow
    attempt budget. A fallback is used only for errors explicitly marked
    fallback-eligible by `error_handler`.
    """
    config = (configuration or settings).validate()
    total_budget = config.max_model_attempts if max_attempts is None else max_attempts
    fallback_budget = config.max_model_fallbacks if max_model_fallbacks is None else max_model_fallbacks
    if total_budget < 1:
        raise ExecutionBudgetExceeded("No model attempts remain in this workflow")
    invoke_kwargs = invoke_kwargs or {}
    retry_executor = RetryExecutor(initial_delay=config.retry_initial_delay_seconds,
                                   max_delay=config.retry_max_delay_seconds)
    used_attempts = 0

    def emit(item):
        nonlocal used_attempts
        if item.get("event") == "attempt_started":
            used_attempts += 1
        if item.get("event") in {"fallback_started", "model_succeeded"}:
            record_recovery(item)
        if on_event:
            on_event(item)

    def call(selected_model, *, fallback=False, budget):
        if budget < 1:
            raise ExecutionBudgetExceeded("No model attempts remain in this workflow")
        base = create_chat_model(model=selected_model, configuration=config)
        if tools is not None:
            bound = base.bind_tools(tools, tool_choice=tool_choice)
        elif response_schema is not None:
            bound = base.with_structured_output(response_schema)
        else:
            bound = base
        attempts_for_model = min(config.max_retries + 1, budget)
        execution = retry_executor.run(
            lambda: bound.invoke(prompt, **invoke_kwargs),
            operation_name="llm.fallback" if fallback else "llm.primary",
            max_attempts=attempts_for_model,
            deadline_monotonic=deadline_monotonic,
            session_id=session_id, case_id=case_id,
            model_identifier=selected_model,
            on_event=emit,
        )
        response = execution.value
        reported = getattr(response, "response_metadata", {}).get("model_name") if hasattr(response, "response_metadata") else None
        emit({"operation": "llm.fallback" if fallback else "llm.primary", "event": "model_succeeded",
              "error_category": None, "attempt_number": execution.attempts,
              "retry_delay_seconds": 0, "model_identifier": reported or selected_model,
              "recovery_outcome": "fallback_succeeded" if fallback else "primary_succeeded",
              "session_id": session_id, "case_id": case_id})
        return response

    try:
        return call(config.primary_model, budget=total_budget)
    except Exception as primary_error:
        decision = classify_exception(primary_error, operation="model")
        remaining = total_budget - used_attempts
        if not decision.model_fallback_allowed or not config.fallback_model or fallback_budget < 1 or remaining < 1:
            raise
        emit({"operation": "llm.fallback", "event": "fallback_started",
              "error_category": decision.category.value, "attempt_number": used_attempts,
              "retry_delay_seconds": 0, "model_identifier": config.fallback_model,
              "recovery_outcome": "switching_model", "session_id": session_id, "case_id": case_id})
        return call(config.fallback_model, fallback=True, budget=remaining)


def invoke_with_fallback(prompt, *, configuration: Optional[Settings] = None, **kwargs):
    """Backward-compatible unbound invocation using the centralized retry policy."""
    return invoke_bound_with_fallback(prompt, configuration=configuration, invoke_kwargs=kwargs)


def classify_complaint(messages, schema, *, configuration: Optional[Settings] = None, **runtime):
    """Use the same retry/fallback policy for structured Pydantic model output."""
    return invoke_bound_with_fallback(messages, response_schema=schema,
                                      configuration=configuration, **runtime)


def invoke_agent(messages, tools, *, configuration: Optional[Settings] = None, **runtime):
    """Use the same retry/fallback policy while preserving the exact tool bindings."""
    return invoke_bound_with_fallback(messages, tools=tools, configuration=configuration, **runtime)
