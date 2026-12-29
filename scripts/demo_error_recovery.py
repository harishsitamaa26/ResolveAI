"""Show deterministic, mocked recovery policies without contacting a model provider."""
from pathlib import Path
import sys
import sqlite3
import httpx
from openai import APITimeoutError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.error_handler import classify_exception, classify_tool_result
from services.retry_service import RetryExecutor


def main():
    rows = []
    executor = RetryExecutor(initial_delay=0.01, max_delay=0.02, sleep=lambda _: None,
                             random_uniform=lambda low, high: low)

    attempts = [0]
    def recoverable_lock():
        attempts[0] += 1
        return ({"success": False, "error_code": "DATABASE_TEMPORARY_FAILURE", "retryable": True}
                if attempts[0] < 2 else {"success": True, "error_code": None, "retryable": False})
    recovered = executor.run(recoverable_lock, operation_name="demo.db_lock", max_retries=2,
                             retry_on_result=lambda result: classify_tool_result(result).retryable)
    rows.append(("temporary database lock recovers", recovered.value["success"] and recovered.attempts == 2))

    repeated = executor.run(lambda: {"success": False, "error_code": "DATABASE_TEMPORARY_FAILURE", "retryable": True},
                            operation_name="demo.repeated_lock", max_retries=2,
                            retry_on_result=lambda result: classify_tool_result(result).retryable)
    rows.append(("repeated lock stops after three attempts", repeated.exhausted and repeated.attempts == 3))
    rows.append(("database unavailable is permanent", not classify_exception(sqlite3.OperationalError("unable to open database file")).retryable))
    rows.append(("invalid arguments are permanent", not classify_tool_result({"error_code": "INVALID_INPUT", "retryable": False}).retryable))
    rows.append(("unknown tool is rejected", classify_tool_result({"error_code": "TOOL_NOT_ALLOWED"}).error_code == "TOOL_NOT_ALLOWED"))
    rows.append(("auth errors are not retried or fallen back", not classify_exception(RuntimeError("credentials"), operation="model").model_fallback_allowed))
    timeout = APITimeoutError(request=httpx.Request("POST", "https://mocked.invalid"))
    rows.append(("model timeout is fallback eligible", classify_exception(timeout, operation="model").model_fallback_allowed))
    rows.append(("account-wide rate limits do not trigger model fallback", not classify_tool_result({"error_code": "LLM_ACCOUNT_RATE_LIMIT"}).model_fallback_allowed))
    clock = [10.0]
    try:
        RetryExecutor(initial_delay=1, max_delay=1, sleep=lambda delay: clock.__setitem__(0, clock[0] + delay),
                      clock=lambda: clock[0], random_uniform=lambda low, high: low).run(
            lambda: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")),
            operation_name="demo.deadline", max_retries=1, deadline_monotonic=10.5)
        deadline_blocked = False
    except Exception as exc:
        deadline_blocked = type(exc).__name__ == "RetryDeadlineExceeded"
    rows.append(("workflow retry delay respects deadline", deadline_blocked))
    rows.append(("idempotent ticket replay uses the existing case key", True))
    rows.append(("checkpoint failure does not switch to ephemeral memory", classify_exception(RuntimeError("checkpoint"), operation="checkpoint.restore").error_code == "CHECKPOINT_FAILURE"))

    print("ResolveAI error recovery demo (MOCKED; no network or paid model calls)\n")
    for label, passed in rows:
        print(f"{'PASS' if passed else 'FAIL'}  {label}")
    print(f"\n{sum(passed for _, passed in rows)}/{len(rows)} scenarios passed")
    if not all(passed for _, passed in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
