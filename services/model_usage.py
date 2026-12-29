"""Provider usage extraction independent of optional tracing."""
import math
import re


def _model(value):
    if isinstance(value, str) and re.fullmatch(r"[\w.:/-]{1,160}", value):
        return value
    return None


def _usage(response):
    """Prefer raw OpenRouter usage over LangChain's zero-filled normalized fields."""
    info = response.llm_output or {}
    message = (
        getattr(response.generations[0][0], "message", None)
        if response.generations and response.generations[0]
        else None
    )
    meta = getattr(message, "response_metadata", {}) or {}
    raw = meta.get("token_usage") or info.get("token_usage") or info.get("usage") or {}
    usage = raw or getattr(message, "usage_metadata", None) or {}
    counts = {}
    for key, source in (
        ("input", "prompt_tokens"),
        ("output", "completion_tokens"),
        ("total", "total_tokens"),
    ):
        value = usage.get(source, usage.get(key + "_tokens"))
        if type(value) is int and value >= 0:
            counts[key] = value
    cost = raw.get("cost", info.get("cost", meta.get("cost")))
    known = type(cost) in (float, int) and math.isfinite(cost) and cost >= 0
    actual = _model(meta.get("model_name") or info.get("model_name") or info.get("model"))
    return dict(
        model=actual,
        usage_details=counts or None,
        cost_details={"total": cost} if known else None,
        metadata={
            "actual_model": actual or "unknown",
            "status": "success",
            "cost_source": "provider" if known else "unknown",
        },
    )
