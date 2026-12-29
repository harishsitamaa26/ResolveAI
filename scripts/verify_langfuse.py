"""Read-only configuration, authentication and trace discovery check."""
import argparse
from datetime import datetime, timedelta, timezone
import os

import httpx

from config.settings import settings
from services import observability as obs


def configured_client():
    if not settings.langfuse_enabled or os.getenv("LANGFUSE_TRACING_ENABLED", "").lower() == "false":
        print("Tracing disabled. Check LANGFUSE_ENABLED and LANGFUSE_TRACING_ENABLED.")
        return None
    sdk = obs.client()
    if sdk is None:
        print("Tracing unavailable. Check both project keys, instance URL, environment and SDK.")
        return None
    print("Environment:", settings.langfuse_tracing_environment)
    if not obs.verify_connection():
        print("Authentication check failed. Check connectivity, project keys and region.")
        return None
    print("Langfuse authentication succeeded.")
    return sdk


def observations(trace_id=None):
    """Read observation names, identifiers and timing via the current Cloud API."""
    now = datetime.now(timezone.utc)
    params = {"fields": "core,basic", "limit": 100,
              "fromStartTime": (now - timedelta(days=1)).isoformat(),
              "toStartTime": (now + timedelta(minutes=1)).isoformat(),
              "environment": settings.langfuse_tracing_environment}
    if trace_id:
        params["traceId"] = trace_id
    else:
        params["name"] = "ResolveAI"
    response = httpx.get(settings.langfuse_base_url + "/api/public/v2/observations",
                         auth=(settings.langfuse_public_key, settings.langfuse_secret_key),
                         params=params, timeout=8)
    response.raise_for_status()
    return response.json()["data"]


def main(trace_id=None):
    sdk = configured_client()
    if sdk is None:
        return 1
    try:
        rows = observations(trace_id)
        if not rows:
            if trace_id:
                print("No observations found for this ID in the last 24 hours. Retry after indexing.")
                return 1
            print("No ResolveAI traces found in the last 24 hours. Run python -m scripts.demo_observability.")
            return 0
        latest = (min if trace_id else max)(rows, key=lambda row: row["startTime"])
        print("Trace start:" if trace_id else "Latest ResolveAI trace:", latest["startTime"])
        print(sdk.get_trace_url(trace_id=latest["traceId"]) or latest["traceId"])
        details = rows if trace_id else observations(latest["traceId"])
        print("Observations in this trace:", len(details))
        print("Model calls:", sum(row["type"] == "GENERATION" for row in details))
        print("Tool calls:", sum(row["type"] == "TOOL" for row in details))
        return 0
    except httpx.HTTPStatusError as exc:
        print("Observation lookup returned HTTP", exc.response.status_code)
        return 1
    except Exception as exc:
        print("Trace lookup failed:", type(exc).__name__)
        return 1


if __name__ == "__main__":
    try:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--trace-id", help="Check a specific trace from the past 24 hours")
        raise SystemExit(main(parser.parse_args().trace_id))
    finally:
        obs.shutdown()
