# ResolveAI agent workflow

This Mermaid diagram is exported from the compiled LangGraph graph by `scripts/export_agent_graph.py`.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	validate_input(validate_input)
	triage(triage)
	assistant(assistant)
	execute_tools(execute_tools)
	observe_results(observe_results)
	validate_resolution(validate_resolution)
	escalate(escalate)
	finalize_response(finalize_response)
	prepare_refund_approval(prepare_refund_approval)
	human_approval(human_approval)
	validate_approval_decision(validate_approval_decision)
	execute_approved_refund(execute_approved_refund)
	reject_refund(reject_refund)
	__end__([<p>__end__</p>]):::last
	__start__ --> validate_input;
	assistant -.-> execute_tools;
	assistant -.-> finalize_response;
	assistant -.-> validate_resolution;
	escalate --> finalize_response;
	execute_approved_refund -.-> escalate;
	execute_approved_refund -.-> finalize_response;
	execute_tools --> observe_results;
	human_approval --> validate_approval_decision;
	observe_results -.-> assistant;
	observe_results -.-> escalate;
	observe_results -.-> finalize_response;
	observe_results -.-> prepare_refund_approval;
	prepare_refund_approval -.-> finalize_response;
	prepare_refund_approval -.-> human_approval;
	reject_refund --> finalize_response;
	triage -.-> assistant;
	triage -.-> escalate;
	triage -.-> finalize_response;
	validate_approval_decision -.-> escalate;
	validate_approval_decision -.-> execute_approved_refund;
	validate_approval_decision -.-> human_approval;
	validate_approval_decision -.-> reject_refund;
	validate_input -.-> finalize_response;
	validate_input -.-> triage;
	validate_resolution -.-> escalate;
	validate_resolution -.-> finalize_response;
	finalize_response --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc

```


## Nodes and state

- `validate_input` rejects empty or oversized complaints and overwrites session, case, and customer IDs from the trusted `ToolContext` held by the graph builder.
- `triage` uses the configured LLM with the Pydantic `ComplaintTriage` schema. It extracts complaint type, sentiment, urgency, order ID, and missing information. Fraud, unauthorized transactions, account compromise, and concrete safety concerns take a deterministic escalation route. Negative sentiment alone does not.
- `assistant` calls the configured model with the system prompt and registered tools. It may return a customer response or tool calls. After tool observations it runs again, so the model can choose a different tool based on results.
- `execute_tools` accepts only canonical tools from the trusted registry. It validates model arguments through each tool's Pydantic schema, pairs every accepted call with a `ToolMessage` carrying the same call ID, records structured results, and enforces step and execution limits. Only classified temporary SQLite lock/busy results are retried, with a bounded attempt count and deadline.
- `prepare_refund_approval` independently verifies current ownership, policy, payment, delivery, and refundable balance, then creates a case-idempotent ticket and pending approval record before the interrupt.
- `human_approval` pauses with a small JSON payload using LangGraph `interrupt()`. The node has no writes before the interrupt and does not catch its control-flow exception.
- `validate_approval_decision` reads the durable supervisor decision and binds it to the saved session, thread, case, and approval ID. A resume payload by itself cannot authorize execution.
- `execute_approved_refund` rechecks the exact approved action and current business state, then records a simulated refund, order status, ticket status, and audit record in one SQLite transaction. The execution service is not registered as a model tool.
- `reject_refund` records the safe customer outcome and closes the ticket without creating a refund.
- `observe_results` records the latest result batch, verified ticket ID, and human-review requirement.
- `validate_resolution` blocks unauthorized refund and compensation completion claims and prevents a response from presenting failed lookups as verified facts.
- `escalate` calls the persistent, idempotent escalation tool. The case is marked escalated only after the returned ticket ID and status are verified; persistence failure becomes a failed case.
- `finalize_response` returns resolved, awaiting-customer, escalated, or failed status with a concise response.

The working state uses LangGraph's `add_messages` reducer for assistant, customer, and tool messages. Tool results and public execution events use append reducers. Counters and case fields reset on a new turn; messages remain in the thread. `PersistentMemoryApplication` compiles this graph with a SQLite checkpointer and passes an application-owned thread ID. Checkpoint storage and session ownership are described in `docs/memory_architecture.md`.

## Boundaries and termination

Customer ID, session ID, and case ID are closure-bound trusted context, not model arguments. When a caller supplies an approved-tool subset, the builder resolves requested names to canonical registry objects, so it cannot substitute implementations. No refund execution, compensation approval, or sensitive replacement execution tool exists.

The default graph allows at most twenty assistant steps and fifteen tool executions; both limits are configurable within bounded ranges. An identical unsuccessful tool call stops after its second failure. Missing order IDs end as `awaiting_customer`; mandatory sensitive cases route to persistent escalation. Eligible refunds persist an exact proposed amount and then pause at `human_approval`. A configured supervisor CLI records approval or rejection; a restarted app resumes the saved thread with `Command(resume=...)`. Model calls use Tenacity retries with capped exponential backoff, jitter, a workflow deadline, and at most one configured fallback. Human waiting time does not consume the later refund execution retry budget. No real payment provider is called.

Regenerate this file from the compiled graph with:

    .venv/bin/python scripts/export_agent_graph.py
