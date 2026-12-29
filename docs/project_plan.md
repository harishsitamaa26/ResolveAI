# ResolveAI Project Plan

This roadmap develops ResolveAI incrementally. Each phase should be tested and reviewed before the next begins.

## Phase 1: Project foundation

- Establish the modular project structure.
- Define configuration loading through environment variables.
- Add Pydantic schemas for fictional customers, orders, complaints, and workflow results.
- Add initial tests for configuration and schema validation.

**Exit check:** Project structure is documented, secrets are not hardcoded, and foundational tests pass.

## Phase 2: SQLite data and persistent state

- Create a SQLite schema for fictional customer and order data.
- Add data-access functions and seed data suitable for the assignment.
- Add persistent storage for conversation or workflow checkpoints.
- Test database operations and state persistence.

**Exit check:** Tests confirm representative reads, writes, and state restoration using fictional data.

## Phase 3: Agent tools

- Implement narrowly scoped support tools, such as order lookup, shipment status lookup, and simulated refund proposals.
- Validate tool inputs and outputs.
- Add explicit failures and bounded retry behavior.
- Test each tool independently.

**Exit check:** Tools return validated results, fail clearly, and never initiate real payment operations.

## Phase 4: LangGraph agent workflow

- Build a ReAct-style workflow with conditional control flow and dynamic tool selection.
- Add multi-step complaint handling and persistent checkpoints.
- Define autonomy boundaries and route sensitive actions to human approval.
- Test routing, tool selection, retry limits, checkpoint recovery, and approval branches.

**Exit check:** Representative complaint scenarios complete end to end, and sensitive actions pause for approval.

## Phase 5: LLM gateway and observability

- Configure Mistral as the primary model through OpenRouter using environment variables.
- Add Langfuse tracing with credentials supplied through environment configuration.
- Handle unavailable model services and malformed responses safely.
- Test configuration and observable workflow behavior without exposing secrets.

**Exit check:** A configured model call can be traced, and missing credentials or service failures produce controlled errors.

## Phase 6: Streamlit interface

- Add a customer-support interface for submitting fictional complaints and reviewing outcomes.
- Show when the agent is acting autonomously and when approval is required.
- Present simulated refund proposals clearly.
- Test core UI flows and verify they call the workflow through the intended boundary.

**Exit check:** A user can run a complaint scenario and understand the agent's actions and approval state.

## Phase 7: End-to-end validation and documentation

- Run the full test suite across representative complaint scenarios.
- Review safety boundaries, bounded retries, persistence, and failure handling.
- Document setup, environment variables, usage, architecture, and known limitations.
- Prepare the project for version control and GitHub sharing without committing secrets or local database files.

**Exit check:** The documented project can be set up and exercised using fictional data, with tests covering the main resolution paths.

## Out of scope

- Connecting to real customer, order, or payment systems.
- Executing real refunds or other real financial actions.

## Step 4: SQLite business database

Implemented in the current project with Python's built-in `sqlite3`. The six-table schema stores customers, orders, shipments, support tickets, simulated refunds, and audit logs. Foreign keys and status checks protect data integrity. Repository functions use parameterized SQL and enforce customer ownership on scoped reads and writes. Seed data uses fictional `example.com` contacts and inserts only missing IDs.

Useful commands:

    .venv/bin/python -m database.init_db
    .venv/bin/python -m database.seed_data
    .venv/bin/python scripts/verify_database.py
    .venv/bin/python -m pytest -q

The default file is `database/resolveai.db`, configurable with `DATABASE_PATH`. Demo orders include `ORD1001` through `ORD1008` and continue through `ORD1040`. Refund execution remains outside this step and always requires human approval under the policy data.

## Step 5: LangChain business tools

Implemented as eleven validated tools in `tools/`, registered by `tools/tool_registry.py`. Customer identity, session ID, case ID, and database selection are supplied through trusted `ToolContext` and are not model-controlled arguments. Reads use the existing parameterized repository functions with customer ownership enforcement. Ticket writes use case-scoped idempotency keys; escalation persists on a support ticket. Policy lookup is read-only, and eligibility checks are deterministic. No financial execution or approval tool is exposed.

Use `.venv/bin/python scripts/verify_tools.py` for local checks against a temporary database and `.venv/bin/python -m pytest -q` for automated coverage. `.venv/bin/python scripts/smoke_tool_calling.py` is an optional paid OpenRouter check and is separate from automated tests. The demo identity is simulated; production authentication and the LangGraph approval interface are not implemented.

**Exit check:** Eleven named tools are registered, ownership and ticket idempotency are enforced, and offline verification plus automated tests pass. The live LLM smoke test is optional and was not run for the implementation verification.

## Step 6: LangGraph agent development

Implemented in `agents/` as a compiled LangGraph `StateGraph` with a ReAct-style model/tool loop. Complaint triage uses the configured LLM and a Pydantic schema. The assistant dynamically selects canonical registered tools, tool outputs are paired to their calls with `ToolMessage` IDs, and observations are fed back into later model turns. Deterministic routing enforces missing-information and sensitive-case paths.

The graph carries in-memory message, trusted context, classification, tool-result, limit, review, ticket, and final-response state. It bounds assistant steps and tool calls, stops repeated unsuccessful calls, and verifies escalation persistence before reporting an escalated status. It uses the current LLM service's retry and one-time fallback configuration without adding another retry loop. SQLite checkpointing is not part of this step.

Commands:

    .venv/bin/python scripts/run_agent_demo.py --customer-id CUST0001 --complaint "Where is my order ORD1001?"
    .venv/bin/python scripts/run_agent_demo.py --live --customer-id CUST0001
    .venv/bin/python scripts/export_agent_graph.py
    .venv/bin/python -m pytest -q

The first command runs a deterministic local mock, including a two-tool iteration based on observed results. `--live` explicitly opts into paid OpenRouter calls. The workflow diagram and node/route explanation are in `docs/agent_workflow.md`. Steps 9 through 11 cover approval, tracing and Streamlit.

**Exit check:** The graph compiles; tests exercise dynamic multi-turn tool selection, bounded loops, authorization, and persistent escalation; and the mocked demo runs without API credits.

## Step 7: Persistent state and memory

Implemented with the installed `langgraph-checkpoint-sqlite` `SqliteSaver`. `memory/CheckpointManager` owns the open saver connection, creates the checkpoint directory, configures SQLite timeout/WAL behavior, and raises a storage error if persistence is unavailable. Checkpoint storage is separate from the business database.

`memory/SessionManager` creates application-generated session, thread, and case IDs and stores customer ownership in an additive `memory_sessions` table in the checkpoint database. `PersistentMemoryApplication` verifies the trusted customer/session pair before invoking the graph or returning messages, summaries, ticket references, or checkpoint metadata. The customer ID remains simulated; production authentication is not implemented.

Persistent graph invocations pass the owned thread ID in LangGraph config. New turns append one ID-tagged human message, reset transient execution fields, retain conversation context, and return only the current turn's tool summary. Repeating the same turn ID does not add a second message. Incomplete workflows must be explicitly resumed before another turn. A new case rotates the trusted case ID while keeping the thread.

`MAX_CONVERSATION_MESSAGES` bounds model context while trimming complete tool-call/`ToolMessage` groups. Prior tool results can resolve references but are not treated as current facts; follow-up actions call current business tools again. Approval fields are application controlled. Ticket writes keep the case ID stable, so replay after a post-write/pre-checkpoint failure returns the same ticket.

Configuration defaults: `CHECKPOINT_PATH=memory/checkpoints.db`, `MEMORY_ENABLED=true`, `MAX_CONVERSATION_MESSAGES=40`, and `CHECKPOINT_TIMEOUT_SECONDS=30`. Run the deterministic restart demonstration with:

    .venv/bin/python scripts/demo_persistent_memory.py --customer-id CUST0001

Run the full automated suite:

    .venv/bin/python -m pytest -q

The automated restart test closes and recreates application/checkpointer connections in one process, then verifies context restoration. Replay testing injects a failure after the ticket write and before graph progress is checkpointed, resumes the saved task, and confirms one database record. This does not guarantee recovery from every hardware, filesystem, or process failure.

**Exit check:** SQLite checkpointing restores authorized conversations across connection restart; session ownership prevents cross-customer access; multi-turn context and bounded message trimming work; and replay does not duplicate ticket writes.

## Step 8: Error recovery, retry mechanisms, and model fallback

Implemented with a centralized `services/error_handler.py` classification policy and `services/retry_service.py` Tenacity executor. Model SDK retries are disabled so one layer owns retry attempts. Model retries use capped exponential backoff, jitter, `Retry-After`, per-operation limits, and the workflow deadline. Only model-specific transient failures can activate one configured fallback; authentication, invalid requests, credits, and account-wide rate limits stop without fallback. Tool retries apply only to explicit temporary SQLite lock/busy results. Unavailable databases, integrity errors, invalid arguments, unknown tools, and authorization errors are not retried.

The graph carries total model/tool attempts, fallback use, active model, recovery status, error details, remaining budgets, and sanitized recovery events. Structured triage output can receive a bounded correction. Tool and workflow limits stop repeated or over-budget work; stable case IDs preserve ticket idempotency through retries and checkpoint replay. The generated graph and current behavior are documented in `docs/agent_workflow.md`.

Configuration is in `.env.example`: `MAX_TOOL_RETRIES`, `LLM_MAX_RETRIES`, retry delay bounds, `MAX_AGENT_STEPS`, `MAX_TOOL_EXECUTIONS`, `MAX_MODEL_FALLBACKS`, `MAX_MODEL_ATTEMPTS`, `WORKFLOW_DEADLINE_SECONDS`, and `MAX_OUTPUT_CORRECTIONS`. Run the deterministic examples with `.venv/bin/python scripts/demo_error_recovery.py`; no network calls are made. Automated recovery and integration tests run with `.venv/bin/python -m pytest -q`.

**Exit check:** Classification, retry limits, deadline handling, tool retry recovery, model fallback eligibility, and error scenarios are covered by mocked tests; the demo passes without paid model requests.

## Step 9: Human-in-the-loop approval

Implemented for simulated refunds. The customer graph uses the existing SQLite checkpointer and interrupts after deterministic eligibility verification and approval persistence. A separate CLI authenticates fictional supervisor IDs against the configured allowlist and records an atomic approve/reject decision. `PersistentMemoryApplication.resume_approval` verifies the approval's session, thread, case, and saved graph interrupt, then resumes through `Command(resume=...)`. The graph retrieves the durable approval decision before routing.

The additive `refund_approvals` migration stores exact action details, verified evidence, lifecycle state, supervisor decision, expiry, execution state, and an idempotency key. A restricted service, not a model tool, rechecks order ownership, policy version, amount, currency, payment and delivery details, refundable balance, expiry, and prior execution before one SQLite transaction inserts the simulated refund, updates order and ticket, marks execution, and records an audit event. Rejection records a safe customer response and creates no refund. Routine inquiries stay autonomous.

Run `.venv/bin/python scripts/demo_human_approval.py` for mocked pause, restart, approve, reject, duplicate-resume, unauthorized decision, and stale-order scenarios. Run `.venv/bin/python -m pytest -q` for the full suite. `scripts/supervisor_approval.py` is the separate local supervisor CLI. Demo supervisor IDs simulate authorization and are not production authentication. All refunds remain simulated.

**Exit check:** A refund case persists and interrupts, an allowlisted supervisor decision survives process restart, the correct saved graph resumes, stale or rejected actions do not execute, and repeated approved execution returns one verified simulated refund.

## Step 10 — Langfuse observability

The shared graph invocation path attaches a sanitized Langfuse 3.7 callback for each execution. Customer turns, interrupted approvals, durable decisions and admin resumes share a pseudonymous session reference. Model and tool spans show latency and outcomes. Recovery events record retries and fallback. See the [observability guide](observability.md).

Run `.venv/bin/python -m pytest -q tests/test_observability.py` to inspect captured spans offline. The tests use temporary SQLite files, a local exporter and mocked OpenRouter responses.

## Step 11C — Role-based Streamlit portals

Separate Streamlit processes provide order or guest access on port 8501 and explicitly enabled local supervisor access on port 8502. They share both SQLite files. The portal service enforces account ownership and supervisor permissions on every operation. The existing persistent workflow handles approval interrupts and simulated execution.

See the [portal guide](ui_guide.md) for demo setup, session boundaries and the two-window walkthrough. Run `.venv/bin/python -m pytest -q` for the regression suite.

## Step 12 — Agent testing, evaluation and performance measurement

Implemented a versioned 50-scenario dataset, isolated controlled and opt-in live runners, SQL and checkpoint assertions, performance and classification metrics, optional Langfuse scores, historical reports and a read-only Admin Evaluation view. The [evaluation guide](evaluation.md) describes the checks, limitations and proposed targets.

Run `python -m pytest -q`, `python -m scripts.run_evaluation --mode mock` and `python -m scripts.generate_evaluation_report`. Inspect missed targets independently of framework regression results. Live model quality requires a separately authorized paid run.
