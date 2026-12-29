# Human approval for simulated refunds

ResolveAI separates an AI recommendation from eligibility, supervisor authorization, and execution. The model may call the existing `check_refund_eligibility` tool. That tool is read-only. The model has no approval tool and no refund execution tool.

## Workflow

1. Triage identifies a refund request and the assistant calls the deterministic eligibility tool.
2. The approval service re-reads the order for the trusted customer, rechecks payment and delivery against `data/company_policies.json`, calculates refundable balance after existing refunds and pending reservations, and rejects an amount outside that balance.
3. It creates the case ticket and `refund_approvals` row in one SQLite transaction. Stable case-derived keys prevent duplicate tickets and approvals. The record binds exact amount and currency to the session, thread, case, customer, order, ticket, and evidence.
4. `human_approval` calls LangGraph `interrupt()` with only the approval ID, ticket/order references, amount, currency, reason, eligibility summary, and instructions. The interrupt node has no writes before the interrupt. The case is `awaiting_approval` while paused.
5. The local admin portal and separate CLI use server-issued, allowlisted supervisor handles to record an atomic decision. The model and customer workflow do not receive this context.
6. `PersistentMemoryApplication.resume_approval()` checks the persisted decision, owned session, thread, case, approval ID, and saved `human_approval` interrupt. It resumes with `Command(resume=...)`. The resume value itself is not trusted; the graph reads the durable approval row.
7. Rejection resolves the ticket with a safe response and inserts no refund. Approval goes to the restricted execution service for a second eligibility and action check.

## Data and execution safety

`database/migrations/002_human_approvals.sql` is an idempotent additive migration. Approval status stays separate from action execution status. Approval statuses are `pending`, `approved`, `rejected`, `expired`, and `cancelled`. Execution statuses distinguish `not_started`, `pending`, `processing`, `failed`, `uncertain`, `blocked`, and `simulated`.

The refund service is not registered in `tools/tool_registry.py`. It requires persisted approval bound to the exact session, thread, case, customer, order, amount, and currency. It rechecks expiry, policy version, payment status, order status, delivery date, currency, amount, refundable balance, and whether a refund already exists. A material change blocks the action and routes the case for renewed review.

On success, one `BEGIN IMMEDIATE` transaction inserts a simulated refund under a unique idempotency key, updates payment and support ticket status, marks the approval executed, and records the audit event. A repeated call returns the existing refund. No payment gateway is used. Supervisor decision reasons are stored internally and omitted from customer messages.

Human waiting time does not consume the model/tool deadline used before the interrupt. Refund execution gets the existing bounded retry policy when the workflow resumes. Approval requests expire after 24 hours by default. Expired, cancelled, rejected, or mismatched approvals cannot authorize execution.

## Supervisor CLI

Configure fictional IDs with `SUPERVISOR_IDS`; `.env.example` supplies demo values. This allowlist simulates assignment authorization and is not production authentication.

    .venv/bin/python scripts/supervisor_approval.py list
    .venv/bin/python scripts/supervisor_approval.py show APR-<approval-id>
    .venv/bin/python scripts/supervisor_approval.py approve APR-<approval-id> --reason "Verified order and policy"
    .venv/bin/python scripts/supervisor_approval.py reject APR-<approval-id> --reason "Policy criteria not met"

To verify a decision saved before graph resumption:

    .venv/bin/python scripts/supervisor_approval.py approve APR-<approval-id> --reason "Verified" --decide-only
    .venv/bin/python scripts/supervisor_approval.py resume APR-<approval-id>

Run the complete mocked demonstration with temporary business and checkpoint databases:

    .venv/bin/python scripts/demo_human_approval.py

`--live` opts into OpenRouter and can consume paid model credits. Automated tests use fake models and temporary SQLite databases.

## Known limitations

- Supervisor allowlisting simulates application identity. It does not provide login, MFA, deployment secrets, or production access control.
- The local admin portal requires explicit opt-in. Anyone with access can act as the demo supervisor.
- Approval expiry is checked on listing, decision, and resume/execution paths; there is no background expiry worker.
- Execution and audit use local SQLite files. This does not guarantee recovery from every filesystem, hardware, or operating-system failure.
- A fictional order number grants access to that order. Guest chat cannot initiate refunds.
