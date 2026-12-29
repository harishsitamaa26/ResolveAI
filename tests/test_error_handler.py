import sqlite3
from pydantic import ValidationError

from services.error_handler import ErrorCategory, classify_exception, classify_tool_result


def test_sqlite_lock_retries_but_unavailable_database_does_not():
    assert classify_exception(sqlite3.OperationalError("database is locked")).category == ErrorCategory.TEMPORARY_DATABASE_LOCK
    unavailable = classify_exception(sqlite3.OperationalError("unable to open database file"))
    assert unavailable.category == ErrorCategory.DATABASE_UNAVAILABLE
    assert unavailable.retryable is False
    assert unavailable.requires_human_escalation is True


def test_only_explicit_temporary_database_tool_result_is_retryable():
    assert classify_tool_result({"error_code": "DATABASE_TEMPORARY_FAILURE", "retryable": True}).retryable
    assert not classify_tool_result({"error_code": "DATABASE_TEMPORARY_FAILURE", "retryable": False}).retryable
    assert not classify_tool_result({"error_code": "NOT_FOUND_OR_ACCESS_DENIED", "retryable": True}).retryable


def test_unknown_exceptions_are_safe_and_permanent():
    result = classify_exception(RuntimeError("secret provider details"))
    assert result.category == ErrorCategory.UNEXPECTED_INTERNAL_ERROR
    assert result.retryable is False
    assert "secret" not in result.safe_message


def test_model_output_validation_has_one_correction_policy():
    from services.error_handler import ErrorCategory
    result = classify_exception(ValidationError.from_exception_data("Output", []), operation="triage")
    assert result.category == ErrorCategory.INVALID_MODEL_OUTPUT
    assert result.retryable is False
    assert result.recovery_action == "one_correction_then_stop"


def test_missing_openrouter_credentials_have_clear_safe_error():
    result = classify_exception(ValueError("OPENROUTER_API_KEY is required"), operation="model")
    assert result.error_code == "LLM_CONFIGURATION_FAILURE"
    assert "credentials or model settings are missing" in result.safe_message
