"""Local measurements use the graph's callbacks even with Cloud export off."""
import json
from time import perf_counter

from langchain_core.callbacks import BaseCallbackHandler

from services import observability
from evaluation.dataset import TOOLS


class Recorder(BaseCallbackHandler):
    def __init__(self, run_id, mode, version, scenario, export=False):
        self.export = export
        self.metadata = dict(
            evaluation_run=run_id, mode=mode, dataset_version=version, scenario=scenario
        )
        self.traces = []
        self.calls = []
        self.models = []
        self.nodes = []
        self.pending = {}

    def on_chain_start(self, serialized, inputs, *, name=None, **kwargs):
        if name and name.isidentifier():
            self.nodes.append(name)

    def on_tool_start(self, serialized, input_str, *, run_id, inputs=None, **kwargs):
        name = serialized["name"]
        item = dict(
            name=name if name in TOOLS else "unknown",
            success=False,
            args={
                k: v
                for k, v in (inputs or {}).items()
                if k in {"ticket_id", "order_id", "category", "complaint_category"}
            },
        )
        self.calls.append(item)
        self.pending[run_id] = item, perf_counter()

    def on_tool_end(self, output, *, run_id, **kwargs):
        item, start = self.pending.pop(run_id)
        data = json.loads(output) if isinstance(output, str) else output
        item.update(
            ms=(perf_counter() - start) * 1000,
            success=data.get("success") is True,
            code=data.get("error_code"),
            retryable=data.get("retryable", False),
            data=data.get("data", {}),
        )

    def on_tool_error(self, error, *, run_id, **kwargs):
        item, start = self.pending.pop(run_id)
        item.update(ms=(perf_counter() - start) * 1000, code="TOOL_EXCEPTION")

    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kwargs):
        item = {"configured": (metadata or {}).get("ls_model_name"), "success": False}
        self.models.append(item)
        self.pending[run_id] = item, perf_counter()

    def on_llm_end(self, response, *, run_id, **kwargs):
        from services.model_usage import _usage

        item, start = self.pending.pop(run_id)
        usage = _usage(response)
        item.update(
            success=True,
            ms=(perf_counter() - start) * 1000,
            model=usage["model"],
            cost=(usage["cost_details"] or {}).get("total"),
            **(usage["usage_details"] or {}),
        )

    def on_llm_error(self, error, *, run_id, **kwargs):
        item, start = self.pending.pop(run_id)
        item.update(ms=(perf_counter() - start) * 1000, error=type(error).__name__)

    def scores(self, checks):
        if not self.export:
            return "off"
        try:
            sdk = observability.client()
            if not sdk or not self.traces:
                return "unavailable"
            for trace in set(self.traces):
                for key, value in checks.items():
                    if type(value) is bool:
                        sdk.create_score(
                            trace_id=trace,
                            name="scenario_" + key,
                            value=int(value),
                            data_type="BOOLEAN",
                            metadata=self.metadata,
                        )
            return "queued"
        except Exception:
            return "unavailable"


def public_calls(calls):
    # Preserve only recognized evidence. Never persist free-form model arguments.
    fields = {
        "eligible",
        "eligible_amount_cents",
        "order_status",
        "shipment_status",
        "payment_status",
        "estimated_delivery",
        "ticket_status",
        "escalation_status",
        "policy_version",
    }
    return [
        {
            **call,
            "args": sorted(call["args"]),
            "data": {k: v for k, v in call.get("data", {}).items() if k in fields},
        }
        for call in calls
    ]
