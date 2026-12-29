"""Optional process-wide Langfuse resources and invocation-local graph tracing."""
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import logging
import re
from threading import Lock
from urllib.parse import urlsplit

from config.settings import settings

logger = logging.getLogger(__name__)
_active = ContextVar("resolveai_callback", default=None)
_lock = Lock()
_client = None
_provider = None
_initialized = False


_evaluation = ContextVar("resolveai_evaluation", default=None)


@contextmanager
def evaluation_scope(recorder):
    """Limit evaluation callbacks, metadata and export consent to this run."""
    token = _evaluation.set(recorder)
    try:
        yield
    finally:
        _evaluation.reset(token)


def _configured(config):
    if not (config.langfuse_enabled and config.langfuse_public_key and config.langfuse_secret_key):
        return False
    url = urlsplit(config.langfuse_base_url)
    local = url.hostname in {"localhost", "127.0.0.1", "::1"}
    return bool(url.hostname and (url.scheme == "https" or (local and url.scheme == "http"))
                and url.username is None and not url.query and not url.fragment
                and (url.port is None or url.port > 0)
                and re.fullmatch("[a-z0-9_-]{1,40}", config.langfuse_tracing_environment)
                and not config.langfuse_tracing_environment.startswith("langfuse"))


def _connect(config):
    from langfuse import Langfuse
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider

    # Keep unrelated OpenTelemetry instrumentation out of this exporter.
    env = config.langfuse_tracing_environment
    provider = TracerProvider(resource=Resource({"langfuse.environment": env}))
    # The SDK's diagnostic messages can include the project key.
    logging.getLogger("langfuse").addFilter(_safe_log)
    sdk = Langfuse(public_key=config.langfuse_public_key, secret_key=config.langfuse_secret_key,
                    host=config.langfuse_base_url, environment=env, timeout=3,
                    tracer_provider=provider)
    return sdk, provider


def _safe_log(record):
    # Never forward SDK diagnostics with arbitrary exception text or credentials.
    record.msg, record.args, record.exc_info, record.exc_text = "Langfuse SDK diagnostic", (), None, None
    return record.levelno >= logging.WARNING


def client():
    global _initialized, _client, _provider
    with _lock:
        if not _initialized:
            _initialized = True
            try:
                if _configured(settings):
                    _client, _provider = _connect(settings)
            except Exception:
                logger.warning("Langfuse unavailable. Continuing without tracing.")
        return _client


def verify_connection():
    """Explicit network check only. Never called during workflow execution."""
    try:
        sdk = client()
        return bool(sdk and sdk.auth_check())
    except Exception:
        return False


def flush():
    try:
        # SDK 3.7 flushes the global provider, even when given a private one.
        if _provider is not None:
            _provider.force_flush(timeout_millis=5000)
        if _client is not None:
            _client.flush()
    except Exception:
        logger.warning("Langfuse flush failed.")


def shutdown():
    """For process teardown only. SDK 3.7 also registers shutdown at exit."""
    global _client, _provider
    with _lock:
        sdk, _client = _client, None
        provider, _provider = _provider, None
    if provider is not None:
        try:
            provider.shutdown()
        except Exception:
            logger.warning("Tracing provider shutdown failed.")
    if sdk is not None:
        try:
            sdk.shutdown()
        except Exception:
            logger.warning("Langfuse shutdown failed.")


def _reference(value):
    return sha256(value.encode()).hexdigest()[:32]


def _metadata(context):
    recorder = _evaluation.get()
    return {**(recorder.metadata if recorder else {}),
            "langfuse_session_id": _reference(context.session_id),
            "case": _reference(context.case_id)}


def record_decision(record):
    """Separate trace since a decision can commit without a graph resume."""
    recorder = _evaluation.get()
    if recorder and not recorder.export:
        return
    try:
        sdk = client()
        if sdk is not None:
            meta = _metadata(record)
            span = sdk.start_observation(name="approval.decision", as_type="span",
                                         metadata={"case": meta["case"], "decision": record.approval_status})
            if recorder:
                recorder.traces.append(span.trace_id)
            span.update_trace(name="approval.decision", session_id=meta.pop("langfuse_session_id"), metadata=meta)
            span.end()
    except Exception:
        logger.warning("Could not trace supervisor decision.")


def record_recovery(item):
    handler = _active.get()
    if handler is not None:
        try:
            handler.recovery(item)
        except Exception:
            logger.warning("Could not trace recovery event.")


def traced_config(config, context, phase):
    """Return a copy with a fresh handler, preserving existing RunnableConfig."""
    try:
        if client() is None:
            return config, None
        from services.tracing_callback import SupportCallback
        from langfuse.langchain import CallbackHandler

        merged = dict(config or {})
        callbacks = merged.get("callbacks") or []
        handlers = callbacks if isinstance(callbacks, list) else callbacks.handlers
        if any(isinstance(h, CallbackHandler) for h in handlers):
            return config, None
        handler = SupportCallback(settings.langfuse_public_key, _metadata(context), phase)
        if isinstance(callbacks, list):
            merged["callbacks"] = [*callbacks, handler]
        else:
            manager = callbacks.copy()
            manager.add_handler(handler, inherit=True)
            merged["callbacks"] = manager
        return merged, handler
    except Exception:
        logger.warning("Could not attach Langfuse callback.")
        return config, None


def invoke_graph(graph, value, config, context, phase):
    recorder = _evaluation.get()
    if recorder:
        from langchain_core.runnables.config import merge_configs
        config = merge_configs(config, {"callbacks": [recorder]})
    handler = None
    if not recorder or recorder.export:
        config, handler = traced_config(config, context, phase)
    token = _active.set(handler)
    try:
        # Never catch or replay the business operation on a telemetry failure.
        return graph.invoke(value, config=config)
    finally:
        _active.reset(token)
        if recorder and handler and handler.last_trace_id:
            recorder.traces.append(handler.last_trace_id)
