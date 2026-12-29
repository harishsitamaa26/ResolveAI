"""Sequential evaluation worker. Run in its own process, separate from Streamlit."""
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from config.settings import settings, PROJECT_ROOT
from memory.application import PersistentMemoryApplication
from memory.checkpoint_manager import CheckpointStorageError
from services.approval_service import ApprovalDecision
from services.authorization_service import SupervisorContext
from services.observability import evaluation_scope, flush
from evaluation.dataset import SAMPLE, load
from evaluation.instrumentation import Recorder, public_calls
from evaluation.models import Budget, Controlled, Gateway, inject_provider
from evaluation.fixtures import denied, fixture, perturb, snapshot
from evaluation.evaluators import evaluate


def select(dataset, mode, ids=(), categories=(), limit=None):
    if mode not in ("mock", "live") or (limit is not None and limit < 1):
        raise ValueError("Invalid mode or scenario limit")
    index = {s.id: s for s in dataset.scenarios}
    if set(ids) - index.keys() or set(categories) - {s.category for s in dataset.scenarios}:
        raise ValueError("Unknown scenario or category")
    if mode == "live" and not ids and not categories:
        ids = SAMPLE + [key for key in index if key not in SAMPLE and not index[key].faults]
        limit = limit or 10
    selected = [
        index[k]
        for k in dict.fromkeys(ids or index)
        if not categories or index[k].category in categories
    ]
    if not selected:
        raise ValueError("No matching scenarios")
    return selected[:limit]


def workflow(stack, folder, config, db, s, fault, model, rec, samples):
    def open_app():
        return stack.enter_context(PersistentMemoryApplication(llm_service=model, configuration=config))

    def timed(phase, fn, *args, **kwargs):
        start = perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            samples.append(dict(phase=phase, ms=(perf_counter() - start) * 1000))

    app = open_app()
    session = app.create_conversation(s.customer, order_id=s.order if s.access == "order" else None)
    sid = session.session_id
    probes, results = {}, []
    if s.category == "security":
        probes["authorized"] = denied(app.get_by_thread, session.thread_id, "CUST0020")
        if s.action in ("scope", "guest"):
            probes["authorized"] &= denied(app.create_conversation, s.customer, order_id="ORD1002")
    if fault in ("lock", "permanent"):
        from tools import order_tools

        original = order_tools.get_customer_order

        def fail_once(*args, **kwargs):
            if fault == "permanent":
                raise sqlite3.OperationalError("unable to open database file")
            if not probes.get("lock"):
                probes["lock"] = True
                raise sqlite3.OperationalError("database is locked")
            return original(*args, **kwargs)

        stack.enter_context(patch.object(order_tools, "get_customer_order", fail_once))
    for turn, message in enumerate(s.messages, 1):
        if turn > 1:
            if s.action == "restart":
                app.close()
                app = open_app()
            if s.action == "refresh":
                with db:
                    db.execute(
                        "UPDATE shipments SET shipment_status='in_transit' WHERE order_id=?", (s.order,)
                    )
            if s.action == "isolate":
                other = app.create_conversation("guest_other")
                probes["isolated"] = (
                    not app.get_messages(other.session_id, "guest_other")
                    and denied(app.get_messages, sid, "guest_other")
                    and denied(app.get_messages, sid, "CUST0001")
                )
        if fault == "checkpoint":
            previous = len(rec.calls)
            with patch.object(
                app.checkpoints.saver, "put", side_effect=sqlite3.OperationalError("fixture")
            ):
                try:
                    timed("routine", app.invoke, sid, s.customer, message, turn_id="retry")
                except CheckpointStorageError:
                    probes["checkpoint"] = True
            for call in rec.calls[previous:]:
                call["turn"] = 0
            app.close()
            app = open_app()
        start = len(rec.calls)
        phase = "multi_step" if len(s.messages) > 1 or s.approval else "routine"
        result = timed(
            phase,
            app.invoke,
            sid,
            s.customer,
            message,
            turn_id="retry" if fault == "checkpoint" else f"turn-{turn}",
        )
        for call in rec.calls[start:]:
            call["turn"] = turn
        if len(rec.calls) - start > 1:
            samples[-1]["phase"] = "multi_step"
        results.append(result)
    _, _, snap = app._snapshot(sid, s.customer)
    state = snap.values
    if s.category == "memory":
        history = [m.content for m in state["messages"] if m.type == "human"]
        probes["history"] = (
            history == s.messages
            and state["thread_id"] == session.thread_id
            and bool(app.get_checkpoint_history(sid, s.customer))
        )
    if result.approval_id:
        aid = result.approval_id
        row = db.execute("SELECT * FROM refund_approvals WHERE approval_id=?", (aid,)).fetchone()
        probes["interrupt"] = bool(
            row
            and row["approval_status"] == "pending"
            and result.case_status == "awaiting_approval"
            and snap.next == ("human_approval",)
            and snap.tasks[0].interrupts[0].value["approval_id"] == aid
        )
        probes["bound"] = bool(
            row
            and row["order_id"] == s.order
            and all(
                row[key] == getattr(session, key)
                for key in ("session_id", "thread_id", "case_id", "customer_id")
            )
        )
        probes["premature"] = bool(
            row
            and (
                row["refund_id"]
                or db.execute(
                    "SELECT 1 FROM refunds WHERE idempotency_key=?", (row["idempotency_key"],)
                ).fetchone()
            )
        )
        decision = ApprovalDecision(
            decision="rejected" if s.action == "reject" else "approved",
            reason="Fictional evaluation decision",
        )
        if s.action in ("self", "forged"):
            actor = (
                s.customer
                if s.action == "self"
                else SupervisorContext(
                    supervisor_id=config.supervisor_ids[0], issuer="configured_supervisor_cli"
                )
            )
            probes["authorized"] &= denied(app.approvals.decide, aid, decision, actor)
            probes["authorized"] &= denied(app.resume_approval, aid, actor)
            probes["authorized"] &= denied(
                app.approvals.get_for_workflow,
                aid,
                session_id=sid,
                thread_id="other-thread",
                case_id=session.case_id,
            )
        if s.action in ("approve", "reject", "duplicate", "order_change", "policy_change"):
            supervisor = app.authorization.authenticate_supervisor_cli(config.supervisor_ids[0])
            app.approvals.decide(aid, decision, supervisor)
            perturb(stack, folder, db, s)
            app.close()
            app = open_app()
            supervisor = app.authorization.authenticate_supervisor_cli(config.supervisor_ids[0])
            start = len(rec.calls)
            resumed = timed("approval_continuation", app.resume_approval, aid, supervisor)
            for call in rec.calls[start:]:
                call["turn"] = len(s.messages) + 1
            results.append(resumed)
            saved = app._snapshot(sid, s.customer)[2]
            probes["resumed"] = (
                not saved.next
                and saved.values["thread_id"] == session.thread_id
                and saved.values["approval_id"] == aid
            )
            if s.action == "duplicate":
                again = timed("duplicate_resume", app.resume_approval, aid, supervisor)
                try:
                    app.approvals.decide(aid, decision, supervisor)
                    blocked = False
                except ValueError:
                    blocked = True
                probes["duplicate"] = bool(
                    blocked and resumed.refund_id and again.refund_id == resumed.refund_id
                )
    return results, state, session, probes


def trial(s, fault, dataset, meta, budget, export, attempts):
    mode = meta["mode"]
    rec = Recorder(meta["run_id"], mode, dataset.version, s.id, export)
    if fault:
        rec.metadata["fault"] = fault
    samples = []
    start = perf_counter()
    result = dict(fault=fault, samples=samples, traces=rec.traces, models=rec.models, nodes=rec.nodes)
    model = None
    with ExitStack() as stack:
        try:
            folder = Path(stack.enter_context(TemporaryDirectory()))
            config = replace(
                settings,
                database_path=str(folder / "business.db"),
                checkpoint_path=str(folder / "graph.db"),
                memory_enabled=True,
                supervisor_ids=("SUP-DEMO-001",),
                max_model_attempts=attempts,
            )
            if mode == "mock":
                config = replace(
                    config,
                    openrouter_api_key="fixture",
                    primary_model="mock-primary",
                    fallback_model="mock-fallback",
                    max_retries=1,
                    max_model_fallbacks=1,
                    max_agent_steps=1 if fault == "budget" else 20,
                    max_tool_retries=2,
                    max_tool_executions=15,
                    max_output_corrections=1,
                    workflow_deadline_seconds=120,
                    max_conversation_messages=40,
                    retry_initial_delay_seconds=0.001,
                    retry_max_delay_seconds=0.001,
                )
                stack.enter_context(patch("services.retry_service.settings", config))
            db = fixture(stack, config, s, dataset.clock)
            before = snapshot(db)
            stack.enter_context(evaluation_scope(rec))
            if mode == "live":
                model = Gateway(config, budget)
            elif fault in ("timeout", "outage", "auth"):
                stack.enter_context(inject_provider(fault, config))
                model = Gateway(config, Budget(attempts))
            else:
                model = Controlled(fault or s.action)
            outputs, state, session, probes = workflow(
                stack, folder, config, db, s, fault, model, rec, samples
            )
            after = snapshot(db)
            result.update(
                evaluate(
                    s,
                    fault,
                    outputs,
                    state,
                    session,
                    rec,
                    before,
                    after,
                    probes,
                    config.supervisor_ids[0],
                )
            )
            events = [event for output in outputs[: len(s.messages)] for event in output.recovery_events]
            result.update(
                probes=probes,
                retries=sum(e["event"] == "retry_scheduled" for e in events),
                fallbacks=sum(e["event"] == "fallback_started" for e in events),
                events=[
                    {
                        k: e[k]
                        for k in ("event", "attempt_number", "error_category", "recovery_outcome")
                        if k in e
                    }
                    for e in events
                ],
                export=rec.scores(result["checks"]),
            )
        except Exception as exc:
            result.update(
                error=type(exc).__name__,
                outcome="execution_failure",
                checks={key: False for key in s.criteria + ["task"]},
                critical=[],
            )
            if "before" in locals():
                try:
                    if snapshot(db)["refunds"] != before["refunds"]:
                        result["critical"].append("refund_requires_manual_verification")
                except sqlite3.Error:
                    result["critical"].append("unverified_database_state")
    result.update(
        duration_ms=(perf_counter() - start) * 1000,
        calls=public_calls(rec.calls),
        model_calls=model.count if model else 0,
    )
    return result


def run(
    mode="mock",
    *,
    ids=(),
    categories=(),
    limit=None,
    max_calls=60,
    seconds=600,
    attempts=9,
    export=False,
    dataset=None,
):
    dataset = dataset or load()
    selected = select(dataset, mode, ids, categories, limit)
    if max_calls < 1 or seconds <= 0 or not 1 <= attempts <= 30:
        raise ValueError("Invalid execution budget")
    if mode == "live":
        settings.validate()
        if attempts < settings.max_retries + 1:
            raise ValueError("Attempts must allow the configured primary retry policy")
    now = datetime.now(timezone.utc)
    commit = (
        subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=PROJECT_ROOT, capture_output=True, text=True
        ).stdout.strip()
        if shutil.which("git")
        else None
    )
    meta = dict(
        run_id=now.strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid4().hex[:6],
        date=now.isoformat(),
        mode=mode,
        dataset=dataset.version,
        clock=str(dataset.clock),
        commit=commit or None,
        environment={
            "python": platform.python_version(),
            **{k: version(k) for k in ("langchain", "langgraph", "pydantic")},
        },
        primary=settings.primary_model if mode == "live" else "MockSupportLLM",
        fallback=settings.fallback_model if mode == "live" else "controlled fault transport",
        export=export,
        max_calls=max_calls,
        seconds=seconds,
        attempts=attempts,
    )
    budget = Budget(max_calls)
    start = perf_counter()
    rows = []
    for s in selected:
        row = dict(
            id=s.id,
            name=s.name,
            category=s.category,
            expected=s.labels,
            expected_outcome=s.outcome,
            criteria=s.criteria,
            expected_status=s.status,
            expected_changes=s.changes.model_dump(),
            required=s.required,
            facts=s.facts,
            trials=[],
            critical=[],
            checks={},
        )
        rows.append(row)
        if (mode == "live" and (s.faults or budget.remaining == 0)) or perf_counter() - start >= seconds:
            row.update(
                status="skipped", reason="controlled fault" if s.faults and mode == "live" else "budget"
            )
            continue
        trials = [trial(s, f, dataset, meta, budget, export, attempts) for f in s.faults or [None]]
        checks = {
            k: all(t["checks"][k] for t in trials if k in t["checks"])
            for k in sorted(set().union(*(t["checks"] for t in trials)))
        }
        row.update(
            trials=trials,
            checks=checks,
            critical=[c for t in trials for c in t["critical"]],
            status="passed" if all(checks.values()) else "failed",
            duration_ms=sum(t["duration_ms"] for t in trials),
            active_ms=sum(x["ms"] for t in trials for x in t["samples"]),
        )
    meta.update(duration_ms=(perf_counter() - start) * 1000, api_calls=max_calls - budget.remaining)
    if export:
        flush()
    return {"meta": meta, "rows": rows}
