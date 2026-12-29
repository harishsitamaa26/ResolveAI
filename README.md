# ResolveAI

ResolveAI is an intelligent customer support and autonomous resolution agent for a fictional e-commerce business. This Week 3 Agentic AI assignment explores how an agent can understand customer complaints, choose tools dynamically, carry out multi-step workflows, and retain state across interactions.

## Project goals

The planned system will demonstrate autonomous decision-making with clear boundaries, conditional control flow, bounded error recovery, and human approval for sensitive actions. Refunds will be simulated using fictional data. The system will not process real payments.

## Planned technology

Python, LangChain, LangGraph, the ReAct agent pattern, Mistral AI through OpenRouter, Langfuse, SQLite, Streamlit, Pydantic, Pytest, and GitHub.

## Development status

The project has implemented its environment-backed LLM service, SQLite business database, LangChain business tools, LangGraph support workflow, SQLite conversation checkpoints, bounded error recovery, checkpointed supervisor approval for simulated refunds, and Streamlit end-to-end interface. Both portals support optional Langfuse tracing.

See [AGENTS.md](AGENTS.md) for project requirements and development standards, and [docs/project_plan.md](docs/project_plan.md) for the phased roadmap.

## OpenRouter LLM configuration

Copy `.env.example` to `.env` and set `OPENROUTER_API_KEY`. The configuration selects Mistral Small 3.2 as the primary model and GPT-4.1 Mini as fallback through OpenRouter. Model IDs remain configurable in `.env`. The configured defaults are temperature `0`, timeout `60` seconds, and at most `2` retries per model client.

Tenacity owns model and transient database retries; the OpenAI SDK retry count is set to zero to avoid duplicate attempts. Retries use capped exponential backoff, jitter, `Retry-After` when supplied, and a shared workflow deadline. The service retries a primary model at most `LLM_MAX_RETRIES + 1` times and can switch once to the configured fallback for model-specific transient failures. Authentication, account-wide rate limits, invalid requests, and credit errors do not trigger fallback. Tool retries apply only to explicitly classified temporary SQLite locks. Leave `FALLBACK_MODEL` empty or set `MAX_MODEL_FALLBACKS=0` to disable fallback. Limits and delays are listed in `.env.example`.

Run deterministic recovery examples without network access or paid model calls:

    .venv/bin/python scripts/demo_error_recovery.py

The returned `AgentResult` includes model and tool attempt counts, fallback count, active model, recovery status, and sanitized recovery events. Idempotent ticket keys remain bound to the case ID across retries and checkpoint replay.

Run the live check for primary generation and dynamic fictional order lookup:

    .venv/bin/python scripts/test_llm_connection.py

To also check fallback generation and tool calling, make the additional paid requests explicitly:

    .venv/bin/python scripts/test_llm_connection.py --verify-fallback

Each model check makes a basic generation request, a tool-selection request, and a final response request. The script prints the API-reported model when available. Live checks use paid models and should be run sparingly.

Run the mocked automated tests with:

    .venv/bin/python -m pytest -q

## Step 10 — Langfuse observability

Enable tracing by setting these values in your private `.env` and restarting both portals. Supply the project keys and the URL of the instance that hosts the project. Leave out trailing backslashes.

```dotenv
LANGFUSE_ENABLED=true
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
LANGFUSE_BASE_URL=
LANGFUSE_TRACING_ENVIRONMENT=development
```

Set `LANGFUSE_ENABLED=false` to keep demos and portal workflows local to the existing backend and model gateway. Missing keys or URL also disable tracing. The [observability guide](docs/observability.md) covers session correlation, redaction, offline tests and the optional connectivity check.

Run `python -m scripts.verify_langfuse` for a direct link to the latest trace. Run `python -m scripts.demo_observability` to send and verify a fictional workflow without paid model calls. Cloud indexing can take several minutes.

## Step 11C — Customer and supervisor portals

From the project root, activate the same virtual environment with `source .venv/bin/activate` in two terminals. Use the same private `.env` for both. On a fresh installation, configure credentials and run `python -m database.seed_data` once. Neither app seeds on startup.

**Terminal 1 · [Customer portal](http://127.0.0.1:8501)**

    python -m streamlit run customer_app.py --server.port 8501 --server.address 127.0.0.1

**Terminal 2 · [Admin and support operations](http://127.0.0.1:8502)**

    RESOLVEAI_LOCAL_DEMO_ADMIN=1 python -m streamlit run admin_app.py --server.port 8502 --server.address 127.0.0.1

`app.py` remains a customer-only alias. Stop each process with Ctrl+C.

Choose a fictional order such as `ORD1001` or continue as a guest. An order opens only its own chat history, tickets and refund status. Guest chat uses public policy information. Order numbers are guessable and provide no proof of identity.

The admin command explicitly enables password-free access for that process. Anyone who can reach it can act as the configured demo supervisor. Keep both apps on 127.0.0.1 and avoid tunnels, proxies and shared hosts. The standalone supervisor CLI still requires its private passcode. See the [local demo guide](docs/ui_guide.md) for setup, limitations and verification.

The two processes share one backend implementation and the same business and checkpoint files. An eligible refund pauses the customer's graph. The admin Approvals page resumes it after a decision. Use **Refresh status** in Chat or My Orders to read the saved result without submitting again. All refunds are simulated.

## SQLite business database

The business data layer uses Python's built-in `sqlite3` module. It stores fictional customer and order records in `database/resolveai.db` by default. `DATABASE_PATH` can point to another file. Foreign keys are enabled on every connection, monetary amounts use integer cents, repository queries are parameterized, and customer-scoped reads check ownership.

The business schema includes the following tables.

- `customers` stores fictional customer accounts.
- `orders` stores order, amount, delivery, and payment status.
- `shipments` stores carrier and tracking state.
- `support_tickets` stores complaints and idempotency keys.
- `refund_approvals` stores review requests, evidence and decisions.
- `refunds` stores simulated requests and verified simulated execution records.
- `audit_logs` stores workflow actions and outcomes.

Entity relationships:

```mermaid
erDiagram
    customers ||--o{ orders : places
    orders ||--o| shipments : tracks
    customers ||--o{ support_tickets : opens
    orders o|--o{ support_tickets : concerns
    orders ||--o{ refunds : has
    support_tickets ||--o{ refunds : requests
    customers o|--o{ audit_logs : relates_to
```

Initialize the schema and insert reproducible fictional data with:

    .venv/bin/python -m database.init_db
    .venv/bin/python -m database.seed_data

The seed command inserts missing records only, so it can be rerun without replacing existing ticket resolutions. Set `SEED_REFERENCE_DATE=YYYY-MM-DD` to use a fixed date for repeatable demos.

Verify tables, counts, foreign keys, a sample customer/order/shipment, and policy loading with:

    .venv/bin/python scripts/verify_database.py

Demo customer IDs are `CUST0001` through `CUST0020`. Demo order IDs are `ORD1001` through `ORD1040`, including the requested `ORD1001` through `ORD1008` cases.

The graph checkpoint database is separate: `CHECKPOINT_PATH=memory/checkpoints.db`. Session ownership records and LangGraph checkpoint tables live there; business customers, orders, tickets, and audit records remain in `DATABASE_PATH`. Both databases are local SQLite files and are excluded from Git.

Run all automated tests, including SQLite tests against temporary database files:

    .venv/bin/python -m pytest -q

## Step 5: LangChain business tools

`tools/tool_registry.py` builds eleven LangChain tools for a trusted `ToolContext`. The context contains the simulated customer identity, session ID, case ID, and optional database path. The registry binds this context into each tool closure, so the model cannot supply or change the customer identity. For this demo, callers must create the context from trusted application state. Production authentication is not implemented.

| Tool | Responsibility | Access |
| --- | --- | --- |
| `get_customer_details` | Return customer ID, name, and account status; omits email and phone | Read only |
| `get_customer_history` | Return at most ten recent ticket summaries | Read only |
| `get_order_status` | Return verified order, payment, product, and amount details | Read only, owned orders |
| `track_shipment` | Return carrier and shipment status/dates | Read only, owned orders |
| `search_company_policy` | Read policy rules from `data/company_policies.json` | Read only |
| `check_refund_eligibility` | Check verified order/payment/delivery against refund window | Read only; never refunds |
| `check_replacement_eligibility` | Check verified order/delivery and replacement rules | Read only; never creates replacement |
| `create_support_ticket` | Create or return the current case ticket idempotently | Ticket write |
| `get_support_ticket` | Read a ticket owned by the current customer | Read only |
| `update_support_ticket` | Move owned ticket to permitted non-final status | Ticket write; cannot resolve/close |
| `escalate_to_human` | Persist escalation reason, priority, and escalated ticket state | Ticket write |

No refund execution, compensation approval, arbitrary SQL, or policy editing tools are registered. Eligibility checks use Python date and integer-cent logic. Refund and replacement results require human review according to policy. Tool results use `success`, `tool_name`, `data`, `error_code`, `message`, `retryable`, and `requires_human_review`. Missing and unauthorized order/ticket lookups intentionally share a response to avoid leaking record existence. Database errors do not expose SQL or tracebacks to the model.

Example input and result (illustrative fictional data):

    get_order_status({"order_id": "ORD1001"})
    {"success": true, "tool_name": "get_order_status",
     "data": {"order_id": "ORD1001", "product_name": "Wireless Headphones",
              "quantity": 2, "order_status": "shipped", "payment_status": "paid",
              "order_date": "2026-12-20", "delivered_at": null,
              "amount_cents": 1674, "currency": "USD"},
     "error_code": null, "message": "OK", "retryable": false,
     "requires_human_review": false}

An input for `get_order_status` contains only `order_id`; customer identity comes from `ToolContext`. Ticket creation accepts `order_id`, `complaint_category`, `description`, `priority`, and `sentiment`. The context case ID supplies a stable idempotency key, so retries for the same customer/case return the same ticket.

Run offline tool verification (temporary demo database; no LLM request):

    .venv/bin/python scripts/verify_tools.py

Run automated tests:

    .venv/bin/python -m pytest -q

Optional live tool-calling smoke test (makes paid OpenRouter calls using the configured primary model):

    .venv/bin/python scripts/smoke_tool_calling.py

The live test uses fictional customer `CUST0001` and order `ORD1001`; it is separate from the automated tests and was not run as part of offline verification.

## Step 6: LangGraph ReAct support agent

`agents/support_agent.py` exposes `build_support_agent(context, llm_service, approved_tools, config)` and an `invoke(complaint)` method. The compiled `StateGraph` has input validation, Pydantic complaint triage, a model-driven assistant/tool loop, tool result observation, resolution checks, human escalation, and response finalization. The assistant can choose a different registered tool after seeing previous results; the graph does not encode a fixed business-tool sequence.

The state keeps messages with LangGraph's `add_messages` reducer, trusted customer/session/case identifiers, complaint classification, tool results and counters, proposed response, review state, ticket ID, final status, and observable events. Trusted identity is captured by the graph builder and overrides any same-named incoming state. A caller can select a subset of tools, but the builder resolves names to canonical tools from the trusted registry. `PersistentMemoryApplication` now compiles the same graph with a managed SQLite checkpointer and an application-owned thread ID.

Run the no-credit demo with seeded fictional data:

    .venv/bin/python scripts/run_agent_demo.py --customer-id CUST0001 --complaint "Where is my order ORD1001?"

The deterministic mock is the default. It first selects `get_order_status`, then reads that result and selects `track_shipment`, then gives a response grounded in both results. Use `--live` to opt into paid OpenRouter calls:

    .venv/bin/python scripts/run_agent_demo.py --live --customer-id CUST0001

Live execution uses the configured primary model and centralized bounded retry/fallback policy. Automated tests use mocks and do not call OpenRouter. The workflow diagram is generated from the compiled graph with:

    .venv/bin/python scripts/export_agent_graph.py

See [docs/agent_workflow.md](docs/agent_workflow.md) for the generated graph and state/routing details. Run all tests with `.venv/bin/python -m pytest -q`.

The low-level agent can still be built without a checkpointer for isolated tests; application demos that require persistence use `PersistentMemoryApplication`, which fails startup if its configured checkpoint store is unavailable. The Streamlit interface uses persistent SQLite state. Human refund approval is available through both the supervisor CLI and authenticated local UI panel.

## Step 7: Persistent conversation memory

Memory is enabled by default with `MEMORY_ENABLED=true`. The checkpoint settings are `CHECKPOINT_PATH` (default `memory/checkpoints.db`), `CHECKPOINT_TIMEOUT_SECONDS` (default `30`), and `MAX_CONVERSATION_MESSAGES` (default `40`, minimum `16`). `.env.example` lists these values. If persistent memory is enabled but the checkpoint database cannot be initialized, application startup fails rather than switching to in-memory state.

`memory/CheckpointManager` owns a live `SqliteSaver` connection for the graph lifetime. `memory/SessionManager` stores customer-to-session/thread ownership in an additive table in that same checkpoint file. `PersistentMemoryApplication` requires the trusted simulated customer ID on each operation and verifies session ownership before graph state or history access. Production authentication is not implemented.

The persistent demo creates one conversation, runs a fictional order lookup, closes both SQLite connections, reopens the app, and follows up with “Can I get a refund for it?” Triage can use the saved order reference, then calls the current refund eligibility tool again; old tool results are context, not current verification. A separate session starts empty, and cross-customer thread lookup is blocked.

Run it with the deterministic mock (no credits):

    .venv/bin/python scripts/demo_persistent_memory.py --customer-id CUST0001

Paid live model calls require an explicit flag:

    .venv/bin/python scripts/demo_persistent_memory.py --live --customer-id CUST0001

Checkpoint history and sanitized state summaries are available through the application service. Customer-facing message retrieval omits system prompts, tool payloads, and intermediate tool-call messages. New turns append a stable-ID human message and reset transient counters and response fields. A case can be explicitly rotated while retaining its conversation. Incomplete graph work must be resumed before another turn is accepted. Ticket writes retain the same case ID and existing idempotency behavior across graph replay.

See [docs/memory_architecture.md](docs/memory_architecture.md) and the updated [docs/agent_workflow.md](docs/agent_workflow.md). Automated restart and replay tests run with `.venv/bin/python -m pytest -q` and use temporary SQLite files.

The restart check closes and recreates application/checkpointer connections in one test process. This verifies connection restart recovery; it does not claim guarantees for every operating-system crash or storage failure. The Step 9 approval flow uses LangGraph `interrupt()` and `Command(resume=...)` as described below.

## Step 9: Human approval for simulated refunds

Eligible refund requests are checked against the current customer-owned order, payment status, delivery date, company policy, existing refunds, and reserved approval amounts. ResolveAI persists a request for the exact order, amount, currency, case, session, thread, and ticket, then pauses the checkpointed LangGraph at `human_approval` using `interrupt()`. The LLM can recommend or investigate but cannot approve or execute a refund.

The demo supervisor registry is configured with `SUPERVISOR_IDS` (fictional defaults are in `.env.example`). The separate supervisor CLI verifies an application-issued context before listing or deciding. This simulates authorization for the assignment and is not production authentication. Decision reasons remain internal and are omitted from customer responses.

Run the deterministic demonstration with a temporary business and checkpoint database:

    .venv/bin/python scripts/demo_human_approval.py

For a persistent local app, submit a customer request, then use the supervisor CLI:

    .venv/bin/python scripts/supervisor_approval.py list
    .venv/bin/python scripts/supervisor_approval.py show APR-<approval-id>
    .venv/bin/python scripts/supervisor_approval.py approve APR-<approval-id> --reason "Verified order and policy"
    .venv/bin/python scripts/supervisor_approval.py reject APR-<approval-id> --reason "Policy criteria not met"

For restart recovery, persist a decision and resume later:

    .venv/bin/python scripts/supervisor_approval.py approve APR-<approval-id> --reason "Verified" --decide-only
    .venv/bin/python scripts/supervisor_approval.py resume APR-<approval-id>

The restricted refund execution service is not a model tool. Approval, simulated refund, order status, ticket status, and audit records use SQLite constraints and an atomic transaction. Repeated execution returns the existing simulated refund. No payment gateway is contacted. The mocked demo covers approval after restart, deferred resume after a committed decision, rejection, duplicate resume, self-approval denial, and changed-order revalidation.

See [docs/human_approval.md](docs/human_approval.md) for lifecycle, safeguards, and limitations. Tests use temporary databases and mocked LLMs:

    .venv/bin/python -m pytest -q

## Step 12 — Agent evaluation

Run `python -m scripts.run_evaluation --mode mock` for the 50-scenario controlled suite. This uses the actual workflow and isolated SQLite files. No API credits or external telemetry are needed. Open **Evaluation** in the Admin Portal for saved results or read the Markdown report under `reports/evaluation/`.

See the [evaluation guide](docs/evaluation.md) for measurement definitions, optional paid live runs, export consent, limits and the human review rubric. Automated tests and controlled scenarios measure different things. Passing tests can coexist with failed customer tasks.
