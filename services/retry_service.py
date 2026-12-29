"""Shared bounded retry policy for transient database and model operations."""
import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Optional

from pydantic import BaseModel
from tenacity import Retrying, retry_if_exception, retry_if_result, stop_after_attempt
from tenacity.wait import wait_base

from config.settings import settings
from services.observability import record_recovery
from services.error_handler import ErrorCategory, classify_exception, classify_tool_result

logger = logging.getLogger(__name__)


class RetryDeadlineExceeded(TimeoutError):
    """A retry wait would exceed the overall workflow deadline."""


class ExecutionBudgetExceeded(RuntimeError):
    """No model/tool attempt remains in the current workflow budget."""


class RecoveryEvent(BaseModel):
    session_id: Optional[str] = None
    case_id: Optional[str] = None
    operation: str
    event: str
    error_category: Optional[str] = None
    attempt_number: int = 0
    retry_delay_seconds: float = 0
    model_identifier: Optional[str] = None
    recovery_outcome: str
    duration_ms: Optional[int] = None


@dataclass
class RetryExecution:
    value: object
    attempts: int
    retry_count: int
    exhausted: bool
    duration_ms: int
    events: list[dict]


def _retry_after_seconds(exc) -> Optional[float]:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or {}
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        try:
            retry_at = parsedate_to_datetime(str(raw))
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


class _BoundedWait(wait_base):
    def __init__(self, initial: float, maximum: float, rng: Callable[[float, float], float]):
        self.initial = initial
        self.maximum = maximum
        self.rng = rng

    def __call__(self, retry_state):
        outcome = retry_state.outcome
        if outcome is not None and outcome.failed:
            retry_after = _retry_after_seconds(outcome.exception())
            if retry_after is not None:
                return min(self.maximum, retry_after)
        base = min(self.maximum, self.initial * (2 ** max(0, retry_state.attempt_number - 1)))
        jitter = self.rng(0.0, min(0.25 * base, 0.5))
        return min(self.maximum, base + jitter)


class RetryExecutor:
    """Execute an operation with Tenacity, bounded backoff, deadline, and event hooks."""
    def __init__(self, *, initial_delay: Optional[float] = None, max_delay: Optional[float] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 random_uniform: Callable[[float, float], float] = random.uniform):
        self.initial_delay = settings.retry_initial_delay_seconds if initial_delay is None else initial_delay
        self.max_delay = settings.retry_max_delay_seconds if max_delay is None else max_delay
        self.sleep = sleep
        self.clock = clock
        self.random_uniform = random_uniform

    def run(self, operation: Callable[[], object], *, operation_name: str,
            max_retries: Optional[int] = None, max_attempts: Optional[int] = None,
            retry_on_result: Optional[Callable[[object], bool]] = None,
            deadline_monotonic: Optional[float] = None,
            session_id: Optional[str] = None, case_id: Optional[str] = None,
            model_identifier: Optional[str] = None,
            on_event: Optional[Callable[[dict], None]] = None) -> RetryExecution:
        configured_retries = settings.max_tool_retries if max_retries is None else max_retries
        total_attempts = max_attempts if max_attempts is not None else configured_retries + 1
        if total_attempts < 1:
            raise ExecutionBudgetExceeded("No attempts remain for this operation")
        started = self.clock()
        if deadline_monotonic is not None and started >= deadline_monotonic:
            raise RetryDeadlineExceeded("Workflow deadline reached before operation start")
        events = []
        attempt_number = 0

        def emit(event_name, *, category=None, attempt=0, delay=0, outcome="running", duration=None):
            item = RecoveryEvent(session_id=session_id, case_id=case_id, operation=operation_name,
                                 event=event_name, error_category=category, attempt_number=attempt,
                                 retry_delay_seconds=delay, model_identifier=model_identifier,
                                 recovery_outcome=outcome, duration_ms=duration).model_dump()
            events.append(item)
            record_recovery(item)
            if on_event is not None:
                on_event(item)
            logger.info("ResolveAI recovery event", extra={
                "operation": operation_name, "event": event_name, "error_category": category,
                "attempt_number": attempt, "retry_delay_seconds": delay,
                "model_identifier": model_identifier, "recovery_outcome": outcome,
                "session_id": session_id, "case_id": case_id,
            })

        def result_is_retryable(value):
            return bool(retry_on_result and retry_on_result(value))

        def exception_is_retryable(exc):
            return classify_exception(exc, operation=operation_name).retryable

        def bounded_operation():
            if deadline_monotonic is not None and self.clock() >= deadline_monotonic:
                raise RetryDeadlineExceeded("Workflow deadline reached before operation start")
            value = operation()
            if deadline_monotonic is not None and self.clock() > deadline_monotonic:
                raise RetryDeadlineExceeded("Operation completed after the workflow deadline")
            return value

        def before_attempt(retry_state):
            nonlocal attempt_number
            attempt_number = retry_state.attempt_number
            emit("attempt_started", attempt=attempt_number, outcome="running")

        def before_sleep(retry_state):
            delay = retry_state.next_action.sleep
            if retry_state.outcome is not None and retry_state.outcome.failed:
                decision = classify_exception(retry_state.outcome.exception(), operation=operation_name)
                category = decision.category.value
            else:
                value = retry_state.outcome.result()
                decision = classify_tool_result(value) if isinstance(value, dict) else None
                category = decision.category.value if decision else None
            if deadline_monotonic is not None and self.clock() + delay >= deadline_monotonic:
                emit("retry_blocked_deadline", category=category, attempt=retry_state.attempt_number,
                     delay=delay, outcome="deadline_exceeded")
                raise RetryDeadlineExceeded("Retry delay would exceed the workflow deadline")
            emit("retry_scheduled", category=category, attempt=retry_state.attempt_number,
                 delay=delay, outcome="retrying")

        retry_policy = retry_if_exception(exception_is_retryable) | retry_if_result(result_is_retryable)
        retrying = Retrying(
            stop=stop_after_attempt(total_attempts),
            wait=_BoundedWait(self.initial_delay, self.max_delay, self.random_uniform),
            retry=retry_policy,
            before=before_attempt,
            before_sleep=before_sleep,
            sleep=self.sleep,
            reraise=True,
            retry_error_callback=lambda state: state.outcome.result(),
        )
        try:
            value = retrying(bounded_operation)
        except Exception as exc:
            decision = classify_exception(exc, operation=operation_name)
            duration = int((self.clock() - started) * 1000)
            emit("operation_failed", category=decision.category.value, attempt=attempt_number,
                 outcome="retry_exhausted" if decision.retryable else "not_retryable", duration=duration)
            raise
        duration = int((self.clock() - started) * 1000)
        exhausted = result_is_retryable(value)
        if exhausted:
            decision = classify_tool_result(value) if isinstance(value, dict) else None
            emit("operation_failed", category=decision.category.value if decision else None,
                 attempt=attempt_number, outcome="retry_exhausted", duration=duration)
        else:
            emit("operation_succeeded", attempt=attempt_number,
                 outcome="recovered" if attempt_number > 1 else "succeeded", duration=duration)
        return RetryExecution(value=value, attempts=attempt_number,
                              retry_count=max(0, attempt_number - 1), exhausted=exhausted,
                              duration_ms=duration, events=events)
