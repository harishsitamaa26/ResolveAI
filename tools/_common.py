"""Shared safe result and error handling for business tools."""
import logging
import json
import sqlite3
from functools import wraps
from langchain_core.tools import tool

from tools.schemas import ToolResult
from services.error_handler import classify_exception

logger = logging.getLogger(__name__)


def result(name, data=None, message="OK", *, requires_human_review=False):
    return ToolResult(success=True, tool_name=name, data=data or {}, message=message,
                      requires_human_review=requires_human_review).model_dump()


def failure(name, code, message, *, retryable=False, requires_human_review=False):
    return ToolResult(success=False, tool_name=name, data={}, error_code=code, message=message,
                      retryable=retryable, requires_human_review=requires_human_review).model_dump()


def guarded(name):
    """Convert expected repository failures to safe, structured results."""
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except ValueError:
                return failure(name, "INVALID_INPUT", "The supplied arguments are invalid.")
            except PermissionError:
                return failure(name, "ACCESS_DENIED", "This record is not available to the current customer.")
            except sqlite3.Error as exc:
                decision = classify_exception(exc, operation=name)
                logger.warning("Business tool database failure tool=%s category=%s", name, decision.category.value)
                return failure(name, decision.error_code, decision.safe_message,
                               retryable=decision.retryable,
                               requires_human_review=decision.requires_human_escalation)
            except Exception as exc:
                decision = classify_exception(exc, operation=name)
                logger.error("Business tool failure tool=%s category=%s", name, decision.category.value)
                return failure(name, decision.error_code, decision.safe_message,
                               retryable=decision.retryable,
                               requires_human_review=decision.requires_human_escalation)
        return wrapped
    return decorate


def safe_tool(*args, **kwargs):
    """Create a LangChain tool whose schema failures are safe structured JSON."""
    factory = tool(*args, **kwargs)
    def decorate(fn):
        item = factory(fn)
        name = item.name
        item.handle_validation_error = lambda _exc: json.dumps(
            failure(name, "INVALID_INPUT", "The supplied arguments are invalid."),
            sort_keys=True,
        )
        return item
    return decorate
