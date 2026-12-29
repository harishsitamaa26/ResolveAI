# ResolveAI · Architecture and evidence map

ResolveAI uses a single ReAct support agent with a separate human supervisor. The two portals are entry points into the same application design. Each process owns its local runtime and connections.

## Execution boundaries

```mermaid
flowchart TD
    C[Customer Portal · 8501] --> P[Portal authorization and ownership]
    A[Admin Portal · 8502] --> P
    P --> M[PersistentMemoryApplication]
    M --> S[SessionManager]
    M --> G[SupportAgent and compiled StateGraph]
    G --> L[LangChain model bindings]
    L --> O[OpenRouter · Mistral Small 3.2 then eligible GPT-4.1 Mini fallback]
    G --> T[Scoped business tools]
    G --> H[Approval nodes and restricted refund service]
    H --> B[(Business SQLite)]
    T --> B
    S --> D[(Checkpoint SQLite)]
    G --> K[SqliteSaver]
    K --> D
    G -. sanitized callbacks .-> F[Langfuse]
    A --> R[Read saved evaluation summaries]
```

| Boundary | Source | Enforcement |
| --- | --- | --- |
| Entry points | [Customer](../customer_app.py), [Admin](../admin_app.py), [portal service](../services/portal.py) | Server-selected roles, session ownership and order scope. The local supervisor requires explicit opt-in. |
| Invocation | [Memory application](../memory/application.py), [support agent](../agents/support_agent.py) | The application recovers the trusted session, case and thread. A thread lock serializes conflicting turns. |
| Flow | [Graph](../agents/graph.py), [nodes](../agents/nodes.py), [routes](../agents/routing.py) | Triage, assistant decisions, tool execution, observation, response validation, escalation and finalization. See the [full graph](agent_workflow.md). |
| Recovery | [LLM service](../services/llm_service.py), [retry executor](../services/retry_service.py) | One retry owner, time and attempt budgets, transient error classification and one eligible model switch. |
| Approval | [Approval nodes](../agents/approval_nodes.py), [approval service](../services/approval_service.py), [execution service](../services/refund_service.py) | The interrupt carries a proposal. Only a verified, stored supervisor decision can authorize a simulated action. |
| Monitoring | [Observability](../services/observability.py), [callback](../services/tracing_callback.py) | Separate handlers per invocation and hashed session references. Missing telemetry leaves business operations available. |

## Tool inventory

The [registry](../tools/tool_registry.py) selects canonical tools. Guest access offers only public policy search. Order access omits both customer-profile tools. A broader trusted backend context can use all eleven.

| Access | Registered tool names |
| --- | --- |
| Read customer data | `get_customer_details`, `get_customer_history` |
| Read order and shipment | `get_order_status`, `track_shipment` |
| Read rules and eligibility | `search_company_policy`, `check_refund_eligibility`, `check_replacement_eligibility` |
| Read a scoped ticket | `get_support_ticket` |
| Write permitted ticket state | `create_support_ticket`, `update_support_ticket`, `escalate_to_human` |

Ticket creation uses a stable case key. The update tool cannot resolve or close tickets. No model-callable tool issues a refund, approves compensation or performs a replacement.

## Data and recovery

The [business schema](../database/schema.sql) and [seed](../database/seed_data.py) use integer cents and fictional records. Counts below come from a new isolated seed. Existing portal files may contain later activity.

| Table | Fresh rows | Purpose |
| --- | ---: | --- |
| customers | 20 | Fictional identity and account status |
| orders | 40 | Ownership, order state, payment, amount and delivery |
| shipments | 30 | Carrier status and dates |
| support_tickets | 15 | Case, status, priority and escalation |
| refunds | 5 | Four requested records and one simulated record |
| refund_approvals | 0 | Exact proposal, evidence, decision and execution state |
| audit_logs | 0 | Durable workflow events |

The separate checkpoint file contains `memory_sessions`, `checkpoints` and `writes`. The first maps trusted customer and order scope to a conversation. The other two hold graph snapshots and pending writes. The message limit controls model context. It does not delete stored history. There is no verified automatic purge schedule.

The two files commit independently. After a failure between a supervisor decision and graph progress, recovery can resume a decided request. The execution service checks identity, case, order, amount, currency, policy fingerprint, payment, delivery, expiry and balance. The simulated refund, order change, ticket change and audit write share one business transaction. Replaying an executed request returns its existing result.

## Verified examples

- **O01** used order lookup followed by tracking. The order was shipped, but the carrier reported a delay. The customer needed both facts.
- **H02** paused and resumed a USD 42.99 simulated refund for ORD1008 after approval. **H03** rejected the request. **H04** checked duplicate prevention. **H05** and **H06** blocked changes in policy or payment state.
- **M05** restored history but missed replacement eligibility after a damage follow-up. The case illustrates why storage integrity and decision accuracy need separate tests.

See the [policy file](../data/company_policies.json), [approval guide](human_approval.md), [memory architecture](memory_architecture.md), [telemetry guide](observability.md) and [evaluation guide](evaluation.md). The system assumes a trusted local demonstration. Order-number access and the password-free supervisor portal do not establish production identity.
