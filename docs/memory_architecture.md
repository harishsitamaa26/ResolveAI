# Persistent memory architecture

ResolveAI uses one SQLite file for LangGraph checkpoints and application-owned session/thread mappings. The business database remains a separate file. `CheckpointManager` owns the live `SqliteSaver` connection; `SessionManager` owns the session table connection. The manager closes both resources explicitly.

```mermaid
flowchart LR
    CUSTOMER[customer_app.py · 8501]
    ADMIN[admin_app.py · 8502]
    PORTAL[Portal service and server-side authorization]
    APP[PersistentMemoryApplication]
    SM[SessionManager<br/>ownership check]
    AGENT[Existing ReAct StateGraph]
    SAVER[SqliteSaver<br/>CheckpointManager]
    CHECK[(memory/checkpoints.db<br/>checkpoints, writes, memory_sessions)]
    TOOLS[Registered business tools]
    BUSINESS[(database/resolveai.db<br/>customers, orders, tickets)]

    CUSTOMER --> PORTAL
    ADMIN --> PORTAL
    PORTAL --> APP
    PORTAL --> BUSINESS
    APP --> SM
    SM -->|owned session + app thread ID| AGENT
    AGENT <-->|per-node state| SAVER
    SAVER --> CHECK
    AGENT --> TOOLS
    TOOLS --> BUSINESS
```

## Ownership and access

`SessionManager` generates a unique `session_id`, `thread_id`, and initial `case_id`. It stores the customer owner alongside timestamps and session status in an additive `memory_sessions` table. The model receives none of these IDs as tool arguments. `PersistentMemoryApplication` looks up a session using both the session ID and trusted customer ID before invoking the graph or returning state, messages, ticket references, or checkpoint history. It never accepts a caller-supplied thread ID for graph access. Production authentication is not implemented; the current CLI uses seeded fictional customer identities.

Both local database files are ignored by Git. `DATABASE_PATH` remains the business store; `CHECKPOINT_PATH` defaults to `memory/checkpoints.db`. Checkpoint and session storage are not silently replaced with in-memory storage when `MEMORY_ENABLED=true`. Invalid or unavailable checkpoint storage fails application construction.

## Turn and case lifecycle

An invocation creates one ID-tagged `HumanMessage` and supplies it to the checkpointed graph. LangGraph's `add_messages` reducer appends it to that thread's saved messages. The turn ID makes a repeated request idempotent: a completed turn with the same ID returns its saved result rather than appending a second message. The caller should reuse its turn ID when retrying an uncertain request.

Each new turn resets tool/step/retry counters, last tool results, prior errors, proposed response, review flags, pending action, and current ticket reference. Conversation messages and historical tool results stay in the checkpoint. A new case explicitly rotates the trusted case ID while retaining the conversation. If LangGraph reports pending nodes, the application refuses a new turn until `resume_pending` uses the supported `graph.invoke(None, config=...)` continuation.

`MAX_CONVERSATION_MESSAGES` is the target context limit. Trimming removes older complete groups and keeps assistant tool calls with their matching `ToolMessage`s; an atomic tool-call group is not split, so an unusually large final group can exceed the target. Tool execution limits bound normal tool-loop growth. Historical tool results can help resolve “it” or “that order,” but the system prompt requires fresh business-tool checks before new decisions.

## Recovery and side effects

LangGraph checkpoints nodes and pending writes in SQLite. If execution fails after a ticket write but before the tool node's graph progress is checkpointed, resuming may run the tool again. Ticket creation and escalation use the existing stable case-scoped idempotency key, so a replay returns the existing ticket. Automated tests inject this failure and verify one ticket row remains.

The restart demonstration closes both application SQLite connections, reopens them, retrieves the same owned thread, and continues a follow-up. This verifies connection restart recovery. It does not establish guarantees for every process, operating-system, or storage failure.

## Sanitized retrieval and approval preparation

The application exposes a summary containing status, classification, message count, review fields, and verified ticket IDs. Message retrieval returns only customer messages and final assistant responses; it omits system prompts, tool payloads, and intermediate tool-call messages. Checkpoint history returns checkpoint IDs, timestamps, and selected metadata, never raw checkpoint values.

`approval_required`, `approval_status`, and `pending_action` are application-owned state fields. The model cannot update them. Eligible refunds persist an approval record in the business database and pause the saved graph thread with LangGraph `interrupt()`. The admin portal and supervisor CLI authenticate an allowlisted supervisor. Resumption verifies the durable decision and its session, thread, case, and approval ID, then uses `Command(resume=...)`; the resume value is not trusted as authorization. See `docs/human_approval.md` for details.

Run the deterministic demonstration and automated tests with:

    .venv/bin/python scripts/demo_persistent_memory.py --customer-id CUST0001
    .venv/bin/python -m pytest -q

## Two local processes

Follow the [local demo guide](ui_guide.md) to configure both apps. Each entry point fixes the accepted role in server code. Only the admin entry point can open the local demo supervisor session with the explicit flag and loopback binding. Anyone who can access this endpoint can act as a supervisor.

Order access resolves the fictional owner from SQLite. A nullable order_id in memory_sessions scopes new conversations. The service checks it before chat access and rebuilds the trusted tool context from the saved row, including on approval resume. Legacy rows with no order binding stay separate. Each guest uses a random guest_ identity with no customer record and only the public policy tool.

Each process caches its own backend, connections and expiring login registry. The customer and admin views share the shell and components in `ui/shared`. The service in `services/portal.py` derives customer ownership from a verified handle or requires a supervisor for internal operations. Future roles need explicit permissions there and in the approval service.

Both processes resolve `DATABASE_PATH` and `CHECKPOINT_PATH` against the project root. Use the same environment and local filesystem. Business queries open short-lived connections. Checkpoint and session managers own separate connections. SQLite uses foreign keys, WAL and configured busy timeouts. Ticket creation and updates take the write reservation before checking current state.

The application holds a nonblocking POSIX file lock per graph thread during invocation, case rotation and resume. The admin decision also runs under this lock after checking the saved interrupt. This allows unrelated conversations to proceed without holding a database transaction across model calls. Refresh after contention. Empty lock files remain beside the checkpoint database in a `.locks` directory. Closing the descriptor releases ownership even on process exit. Keep this directory intact while either app runs.

The business and checkpoint files commit independently. If a process stops after the decision commits, use **Approvals → Decided requests awaiting recovery** to resume the saved thread. The graph checks durable authorization, ownership and eligibility before simulated execution. Refund, ticket and audit writes share a business transaction. Idempotency keys prevent repeated execution. Refreshing either portal reads saved state without replaying the complaint.

This design targets one trusted macOS or Linux machine with local storage. It provides no distributed locking or production identity management. Run `.venv/bin/python -m pytest -q tests/test_streamlit_app.py` to exercise independent processes with temporary stores and mocked model calls.
