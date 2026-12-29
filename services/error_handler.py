"""Central, redacted classification policy for model, tool, and storage failures."""
from enum import Enum
from typing import Optional

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from langchain_core.exceptions import OutputParserException
import sqlite3
from openai import (APIConnectionError, APIStatusError, APITimeoutError,
                    AuthenticationError, PermissionDeniedError, RateLimitError)


class ErrorCategory(str, Enum):
    INVALID_INPUT = "invalid_input"
    MISSING_INFORMATION = "missing_information"
    RECORD_NOT_FOUND = "record_not_found"
    UNAUTHORIZED_ACCESS = "unauthorized_access"
    BUSINESS_POLICY_RESTRICTION = "business_policy_restriction"
    TEMPORARY_DATABASE_LOCK = "temporary_database_lock"
    DATABASE_UNAVAILABLE = "database_unavailable"
    DATABASE_INTEGRITY = "database_integrity"
    TOOL_EXECUTION_FAILURE = "tool_execution_failure"
    TOOL_ARGUMENT_VALIDATION = "tool_argument_validation"
    UNKNOWN_TOOL = "unknown_tool"
    LLM_TIMEOUT = "llm_timeout"
    LLM_RATE_LIMIT = "llm_rate_limit"
    MODEL_RATE_LIMIT = "model_rate_limit"
    LLM_ACCOUNT_RATE_LIMIT = "llm_account_rate_limit"
    LLM_AUTHENTICATION_FAILURE = "llm_authentication_failure"
    LLM_CONFIGURATION_FAILURE = "llm_configuration_failure"
    LLM_INSUFFICIENT_CREDITS = "llm_insufficient_credits"
    LLM_PROVIDER_FAILURE = "llm_provider_failure"
    MODEL_UNAVAILABLE = "model_unavailable"
    INVALID_MODEL_OUTPUT = "invalid_model_output"
    CHECKPOINT_FAILURE = "checkpoint_failure"
    EXECUTION_LIMIT_EXCEEDED = "execution_limit_exceeded"
    WORKFLOW_DEADLINE_EXCEEDED = "workflow_deadline_exceeded"
    UNEXPECTED_INTERNAL_ERROR = "unexpected_internal_error"


class ErrorDecision(BaseModel):
    category: ErrorCategory
    error_code: str
    retryable: bool
    safe_message: str
    model_fallback_allowed: bool = False
    requires_human_escalation: bool = False
    recovery_action: str


POLICIES = {
    ErrorCategory.INVALID_INPUT: ErrorDecision(category=ErrorCategory.INVALID_INPUT, error_code="INVALID_INPUT", retryable=False, safe_message="The supplied information is invalid.", recovery_action="request_corrected_input"),
    ErrorCategory.MISSING_INFORMATION: ErrorDecision(category=ErrorCategory.MISSING_INFORMATION, error_code="MISSING_INFORMATION", retryable=False, safe_message="More information is needed to continue.", recovery_action="ask_customer"),
    ErrorCategory.RECORD_NOT_FOUND: ErrorDecision(category=ErrorCategory.RECORD_NOT_FOUND, error_code="NOT_FOUND_OR_ACCESS_DENIED", retryable=False, safe_message="That record could not be verified for this customer.", recovery_action="ask_customer_to_check_reference"),
    ErrorCategory.UNAUTHORIZED_ACCESS: ErrorDecision(category=ErrorCategory.UNAUTHORIZED_ACCESS, error_code="ACCESS_DENIED", retryable=False, safe_message="That record is not available to this customer.", recovery_action="stop"),
    ErrorCategory.BUSINESS_POLICY_RESTRICTION: ErrorDecision(category=ErrorCategory.BUSINESS_POLICY_RESTRICTION, error_code="POLICY_RESTRICTED", retryable=False, safe_message="Company policy does not allow that action automatically.", requires_human_escalation=True, recovery_action="escalate_or_explain"),
    ErrorCategory.TEMPORARY_DATABASE_LOCK: ErrorDecision(category=ErrorCategory.TEMPORARY_DATABASE_LOCK, error_code="DATABASE_TEMPORARY_FAILURE", retryable=True, safe_message="The database is temporarily busy.", recovery_action="bounded_retry"),
    ErrorCategory.DATABASE_UNAVAILABLE: ErrorDecision(category=ErrorCategory.DATABASE_UNAVAILABLE, error_code="DATABASE_UNAVAILABLE", retryable=False, safe_message="The business database is unavailable.", requires_human_escalation=True, recovery_action="stop_and_escalate_if_possible"),
    ErrorCategory.DATABASE_INTEGRITY: ErrorDecision(category=ErrorCategory.DATABASE_INTEGRITY, error_code="DATABASE_INTEGRITY_ERROR", retryable=False, safe_message="The requested database change could not be safely applied.", recovery_action="stop_and_report"),
    ErrorCategory.TOOL_EXECUTION_FAILURE: ErrorDecision(category=ErrorCategory.TOOL_EXECUTION_FAILURE, error_code="TOOL_EXECUTION_FAILED", retryable=False, safe_message="The requested check could not be completed.", recovery_action="safe_failure_or_escalate"),
    ErrorCategory.TOOL_ARGUMENT_VALIDATION: ErrorDecision(category=ErrorCategory.TOOL_ARGUMENT_VALIDATION, error_code="INVALID_TOOL_ARGUMENTS", retryable=False, safe_message="The tool arguments need correction.", recovery_action="allow_one_model_correction"),
    ErrorCategory.UNKNOWN_TOOL: ErrorDecision(category=ErrorCategory.UNKNOWN_TOOL, error_code="TOOL_NOT_ALLOWED", retryable=False, safe_message="That operation is not available.", recovery_action="reject_and_allow_correction"),
    ErrorCategory.LLM_TIMEOUT: ErrorDecision(category=ErrorCategory.LLM_TIMEOUT, error_code="LLM_TIMEOUT", retryable=True, safe_message="The support model took too long to respond.", model_fallback_allowed=True, recovery_action="bounded_retry_then_fallback"),
    ErrorCategory.LLM_RATE_LIMIT: ErrorDecision(category=ErrorCategory.LLM_RATE_LIMIT, error_code="LLM_RATE_LIMIT", retryable=True, safe_message="The support model is temporarily rate limited.", recovery_action="bounded_retry_same_model"),
    ErrorCategory.MODEL_RATE_LIMIT: ErrorDecision(category=ErrorCategory.MODEL_RATE_LIMIT, error_code="MODEL_RATE_LIMIT", retryable=True, safe_message="The selected model is temporarily rate limited.", model_fallback_allowed=True, recovery_action="bounded_retry_then_fallback"),
    ErrorCategory.LLM_ACCOUNT_RATE_LIMIT: ErrorDecision(category=ErrorCategory.LLM_ACCOUNT_RATE_LIMIT, error_code="LLM_ACCOUNT_RATE_LIMIT", retryable=False, safe_message="The model account is rate limited.", recovery_action="stop_and_check_account"),
    ErrorCategory.LLM_AUTHENTICATION_FAILURE: ErrorDecision(category=ErrorCategory.LLM_AUTHENTICATION_FAILURE, error_code="LLM_AUTHENTICATION_FAILURE", retryable=False, safe_message="The support model is not configured for access.", recovery_action="stop_and_check_configuration"),
    ErrorCategory.LLM_CONFIGURATION_FAILURE: ErrorDecision(category=ErrorCategory.LLM_CONFIGURATION_FAILURE, error_code="LLM_CONFIGURATION_FAILURE", retryable=False, safe_message="OpenRouter credentials or model settings are missing. Configure them in the local environment and retry.", recovery_action="stop_and_check_configuration"),
    ErrorCategory.LLM_INSUFFICIENT_CREDITS: ErrorDecision(category=ErrorCategory.LLM_INSUFFICIENT_CREDITS, error_code="LLM_INSUFFICIENT_CREDITS", retryable=False, safe_message="The configured model account cannot accept this request.", recovery_action="stop_and_check_account"),
    ErrorCategory.LLM_PROVIDER_FAILURE: ErrorDecision(category=ErrorCategory.LLM_PROVIDER_FAILURE, error_code="LLM_PROVIDER_FAILURE", retryable=False, safe_message="The support model provider could not complete the request.", recovery_action="safe_failure"),
    ErrorCategory.MODEL_UNAVAILABLE: ErrorDecision(category=ErrorCategory.MODEL_UNAVAILABLE, error_code="MODEL_UNAVAILABLE", retryable=True, safe_message="The selected support model is temporarily unavailable.", model_fallback_allowed=True, recovery_action="bounded_retry_then_fallback"),
    ErrorCategory.INVALID_MODEL_OUTPUT: ErrorDecision(category=ErrorCategory.INVALID_MODEL_OUTPUT, error_code="INVALID_MODEL_OUTPUT", retryable=False, safe_message="The support model returned an unusable response.", recovery_action="one_correction_then_stop"),
    ErrorCategory.CHECKPOINT_FAILURE: ErrorDecision(category=ErrorCategory.CHECKPOINT_FAILURE, error_code="CHECKPOINT_FAILURE", retryable=False, safe_message="Conversation state could not be safely saved or restored.", requires_human_escalation=True, recovery_action="stop_without_memory_fallback"),
    ErrorCategory.EXECUTION_LIMIT_EXCEEDED: ErrorDecision(category=ErrorCategory.EXECUTION_LIMIT_EXCEEDED, error_code="EXECUTION_LIMIT_EXCEEDED", retryable=False, safe_message="This request reached its safe execution limit.", requires_human_escalation=True, recovery_action="stop_and_escalate_if_possible"),
    ErrorCategory.WORKFLOW_DEADLINE_EXCEEDED: ErrorDecision(category=ErrorCategory.WORKFLOW_DEADLINE_EXCEEDED, error_code="WORKFLOW_DEADLINE_EXCEEDED", retryable=False, safe_message="This request took too long to complete safely.", requires_human_escalation=True, recovery_action="stop_and_escalate_if_possible"),
    ErrorCategory.UNEXPECTED_INTERNAL_ERROR: ErrorDecision(category=ErrorCategory.UNEXPECTED_INTERNAL_ERROR, error_code="INTERNAL_ERROR", retryable=False, safe_message="The request could not be completed safely.", recovery_action="stop_and_report"),
}


def _provider_text(exc: BaseException) -> str:
    """Inspect provider error metadata internally without returning it to callers."""
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        return " ".join(str(value) for value in body.values()).lower()
    return str(body or "").lower()


def classify_exception(exc: BaseException, *, operation: Optional[str] = None) -> ErrorDecision:
    name = type(exc).__name__.lower()
    if operation and operation.startswith("checkpoint"):
        category = ErrorCategory.CHECKPOINT_FAILURE
    elif isinstance(exc, (PydanticValidationError, OutputParserException)):
        category = ErrorCategory.INVALID_MODEL_OUTPUT if operation in {"triage", "model_output"} else ErrorCategory.TOOL_ARGUMENT_VALIDATION
    elif isinstance(exc, (AuthenticationError, PermissionDeniedError)):
        category = ErrorCategory.LLM_AUTHENTICATION_FAILURE
    elif isinstance(exc, APITimeoutError):
        category = ErrorCategory.LLM_TIMEOUT
    elif isinstance(exc, RateLimitError):
        text = _provider_text(exc)
        if any(token in text for token in ("insufficient", "credit", "billing", "quota", "account limit")):
            category = ErrorCategory.LLM_INSUFFICIENT_CREDITS
        elif "model" in text and any(token in text for token in ("rate", "limit", "throttle")):
            category = ErrorCategory.MODEL_RATE_LIMIT
        elif "account" in text:
            category = ErrorCategory.LLM_ACCOUNT_RATE_LIMIT
        else:
            category = ErrorCategory.LLM_RATE_LIMIT
    elif isinstance(exc, APIConnectionError):
        category = ErrorCategory.MODEL_UNAVAILABLE
    elif isinstance(exc, APIStatusError):
        if exc.status_code in (401, 403):
            category = ErrorCategory.LLM_AUTHENTICATION_FAILURE
        elif exc.status_code == 402 or "insufficient" in _provider_text(exc) or "credit" in _provider_text(exc):
            category = ErrorCategory.LLM_INSUFFICIENT_CREDITS
        elif exc.status_code == 429:
            text = _provider_text(exc)
            if any(token in text for token in ("billing", "credits", "quota", "insufficient")):
                category = ErrorCategory.LLM_INSUFFICIENT_CREDITS
            elif "model" in text and any(token in text for token in ("rate", "limit", "throttle")):
                category = ErrorCategory.MODEL_RATE_LIMIT
            elif "account" in text:
                category = ErrorCategory.LLM_ACCOUNT_RATE_LIMIT
            else:
                category = ErrorCategory.LLM_RATE_LIMIT
        elif exc.status_code >= 500:
            category = ErrorCategory.MODEL_UNAVAILABLE
        else:
            category = ErrorCategory.LLM_PROVIDER_FAILURE
    elif isinstance(exc, ValueError) and "OPENROUTER_API_KEY" in str(exc):
        category = ErrorCategory.LLM_CONFIGURATION_FAILURE
    elif isinstance(exc, sqlite3.OperationalError):
        text = str(exc).lower()
        category = ErrorCategory.TEMPORARY_DATABASE_LOCK if any(token in text for token in ("locked", "busy")) else ErrorCategory.DATABASE_UNAVAILABLE
    elif isinstance(exc, sqlite3.IntegrityError):
        category = ErrorCategory.DATABASE_INTEGRITY
    elif isinstance(exc, sqlite3.Error):
        category = ErrorCategory.DATABASE_UNAVAILABLE
    elif "checkpointstorageerror" in name:
        category = ErrorCategory.CHECKPOINT_FAILURE
    elif "retrydeadlineexceeded" in name:
        category = ErrorCategory.WORKFLOW_DEADLINE_EXCEEDED
    else:
        category = ErrorCategory.UNEXPECTED_INTERNAL_ERROR
    return POLICIES[category].model_copy(deep=True)


TOOL_ERROR_CATEGORIES = {
    "INVALID_INPUT": ErrorCategory.INVALID_INPUT,
    "INVALID_TOOL_ARGUMENTS": ErrorCategory.TOOL_ARGUMENT_VALIDATION,
    "NOT_FOUND_OR_ACCESS_DENIED": ErrorCategory.RECORD_NOT_FOUND,
    "ACCESS_DENIED": ErrorCategory.UNAUTHORIZED_ACCESS,
    "UNKNOWN_POLICY_CATEGORY": ErrorCategory.INVALID_INPUT,
    "POLICY_RESTRICTED": ErrorCategory.BUSINESS_POLICY_RESTRICTION,
    "DATABASE_TEMPORARY_FAILURE": ErrorCategory.TEMPORARY_DATABASE_LOCK,
    "DATABASE_UNAVAILABLE": ErrorCategory.DATABASE_UNAVAILABLE,
    "DATABASE_ERROR": ErrorCategory.DATABASE_INTEGRITY,
    "TOOL_NOT_ALLOWED": ErrorCategory.UNKNOWN_TOOL,
    "MAX_TOOL_EXECUTIONS": ErrorCategory.EXECUTION_LIMIT_EXCEEDED,
    "MAX_AGENT_STEPS": ErrorCategory.EXECUTION_LIMIT_EXCEEDED,
    "MAX_MODEL_ATTEMPTS": ErrorCategory.EXECUTION_LIMIT_EXCEEDED,
    "CHECKPOINT_FAILURE": ErrorCategory.CHECKPOINT_FAILURE,
}


def classify_tool_result(value: dict) -> ErrorDecision:
    code = value.get("error_code") or ""
    category = TOOL_ERROR_CATEGORIES.get(code, ErrorCategory.TOOL_EXECUTION_FAILURE)
    decision = POLICIES[category].model_copy(deep=True)
    if value.get("retryable") and category == ErrorCategory.TEMPORARY_DATABASE_LOCK:
        decision.retryable = True
    else:
        decision.retryable = False if category == ErrorCategory.TEMPORARY_DATABASE_LOCK else decision.retryable
    return decision
