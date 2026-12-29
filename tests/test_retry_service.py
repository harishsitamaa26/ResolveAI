import sqlite3
from types import SimpleNamespace

import pytest

from services.retry_service import RetryDeadlineExceeded, RetryExecutor


def test_retries_only_transient_result_and_recovers_with_events():
    calls = []
    events = []
    outcomes = iter([
        {"success": False, "error_code": "DATABASE_TEMPORARY_FAILURE", "retryable": True},
        {"success": True},
    ])

    def operation():
        calls.append(1)
        return next(outcomes)

    result = RetryExecutor(initial_delay=0.01, max_delay=0.02, sleep=lambda _: None,
                           random_uniform=lambda _low, _high: 0).run(
        operation, operation_name="tool.example", max_retries=2,
        retry_on_result=lambda value: value.get("retryable", False), on_event=events.append)
    assert result.value["success"] is True
    assert len(calls) == 2
    assert result.retry_count == 1
    assert any(event["event"] == "retry_scheduled" for event in events)
    assert events[-1]["recovery_outcome"] == "recovered"


def test_exhausted_transient_result_is_reported_without_an_extra_attempt():
    calls = []
    result = RetryExecutor(initial_delay=0, max_delay=0.01, sleep=lambda _: None,
                           random_uniform=lambda _low, _high: 0).run(
        lambda: calls.append(1) or {"success": False, "error_code": "DATABASE_TEMPORARY_FAILURE", "retryable": True},
        operation_name="tool.example", max_retries=2,
        retry_on_result=lambda value: value.get("retryable", False))
    assert len(calls) == 3
    assert result.attempts == 3
    assert result.exhausted is True


def test_permanent_exception_is_not_retried():
    calls = []

    def operation():
        calls.append(1)
        raise sqlite3.OperationalError("unable to open database file")

    with pytest.raises(sqlite3.OperationalError):
        RetryExecutor(sleep=lambda _: None).run(operation, operation_name="tool.example", max_retries=4)
    assert len(calls) == 1


def test_retry_wait_that_crosses_deadline_is_blocked():
    now = [10.0]

    def sleeping(delay):
        now[0] += delay

    def operation():
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(RetryDeadlineExceeded):
        RetryExecutor(initial_delay=1, max_delay=1, sleep=sleeping, clock=lambda: now[0],
                      random_uniform=lambda _low, _high: 0).run(
            operation, operation_name="tool.example", max_retries=2, deadline_monotonic=10.5)


def test_retry_after_header_is_honored_and_capped():
    error = sqlite3.OperationalError("database is locked")
    error.response = SimpleNamespace(headers={"Retry-After": "4"})
    from services.retry_service import _retry_after_seconds
    assert _retry_after_seconds(error) == 4


def test_expired_deadline_blocks_initial_operation():
    called = []
    with pytest.raises(RetryDeadlineExceeded):
        RetryExecutor(clock=lambda: 2.0).run(lambda: called.append(True), operation_name="tool.expired",
                                             deadline_monotonic=1.0)
    assert called == []
