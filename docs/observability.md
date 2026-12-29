# Step 10 — Langfuse observability

## Setup and checks

The verified environment uses Python 3.9.12, LangChain 0.3.30, langchain-core 0.3.86, langchain-openai 0.3.35, LangGraph 0.6.11 and Langfuse 3.7.0. The [official integration guide](https://langfuse.com/integrations/frameworks/langchain) explains callback propagation. This project pins the installed SDK because the adapter uses the [3.7 callback lifecycle](https://github.com/langfuse/langfuse-python/blob/v3.7.0/langfuse/langchain/CallbackHandler.py), including its internal observation detach hook. Recheck the export tests before changing SDK versions.

Use the [README settings](../README.md#step-10--langfuse-observability) in the private project-root `.env`. Shell variables take precedence. ResolveAI passes `LANGFUSE_BASE_URL` to the [3.7 client](https://github.com/langfuse/langfuse-python/blob/v3.7.0/langfuse/_client/client.py) as `host`. The SDK's `LANGFUSE_HOST` is also accepted when the base URL is empty. Use HTTPS, or HTTP for a loopback instance. Set the same project and environment in both processes. Restart them after changing configuration.

## Find a trace in Langfuse Cloud

Run these commands from the project root with the virtual environment active.

    python -m scripts.verify_langfuse
    python -m scripts.demo_observability

The verifier checks authentication and prints a direct link to the latest ResolveAI trace in the configured environment over the past 24 hours, plus model and tool counts. The demo uses temporary databases and a fictional order. It sends a sanitized workflow with two real tool calls and a mock model, so expect zero paid generations. It prints the link immediately and checks Cloud for up to about five minutes. Indexing can take several minutes. To recheck without generating another trace, use the command printed by the demo.

    python -m scripts.verify_langfuse --trace-id TRACE_ID

Open the printed link while signed into the project that owns the keys. In the UI, select the configured environment (normally `development`), clear other filters and choose the last 24 hours. Opening a portal alone does not run the graph. Send a chat message to generate a trace.

These commands use the [Observations API v2](https://langfuse.com/faq/all/deprecated-api-migration) for readback. The SDK's legacy trace listing endpoint returns HTTP 410 on Cloud. The application continues to export via OTLP. Counts cover up to 100 observations per query.

Run offline automated checks with the following commands. Pytest disables live tracing before collection. Tracing tests replace the OTLP export method and use synthetic project credentials.

    .venv/bin/python -m pytest -q tests/test_observability.py
    .venv/bin/python -m pytest -q

With tracing enabled, the following demo sends sanitized telemetry to the configured project. The default mock model incurs no OpenRouter charges and produces no generation spans.

    .venv/bin/python scripts/demo_human_approval.py

For real generations, use the [portal walkthrough](ui_guide.md) with fictional data. Live models can consume credits. Filter Langfuse by environment and open a `ResolveAI` trace. Check the node sequence, model and tool durations, and final case status. Open its session to see follow-ups and the separate `approval.decision` and resume traces. A decision can commit before the admin process resumes the graph.

## Execution and data boundaries

- Each process initializes one client lazily. Each graph invocation gets a fresh callback. LangChain propagates it to the graph nodes, routing functions, structured triage, bound models and eleven registered tools. The callback stays outside checkpoint state. Completed turn replays reuse saved results without generating new executions.
- Session and case references are stable truncated hashes. Treat them as pseudonyms. The adapter excludes prompts, completions, tool values, customer and order details, checkpoint payloads, supervisor notes, raw exceptions and credentials. Tool inputs retain recognized argument names with redacted values. The SDK uses project credentials for transport authentication.
- Generation spans show configured and reported model names, OpenRouter as the gateway, latency and available token counts. Provider cost is recorded when supplied. A cost source of `unknown` means ResolveAI has no reported cost. Langfuse may independently display estimates from its pricing catalog. The underlying client may substitute the configured model when the provider omits the model name.
- Tool spans report success, structured failure codes, retryability and attempt outcome. Recovery events show scheduled delays, exhausted attempts, recovery and fallback. Interrupts are normal workflow pauses. Terminal status and simulated execution status come from graph state.
- Disabled, incomplete or unavailable tracing leaves business operations active. Export is asynchronous and best effort. The SDK and isolated OpenTelemetry provider register exit cleanup. Short-lived callers can use `services.observability.flush()` before inspecting traces. Reserve `shutdown()` for process teardown. Abrupt exit or an outage can lose spans. SQLite remains the source of truth for decisions and simulated refunds.
