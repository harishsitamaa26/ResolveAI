# ResolveAI

Intelligent Customer Support and Autonomous Resolution Agent

Mastering Agentic AI Certification

Week 3 Project — Build Your AI Agent

Track 2 — Code-heavy implementation

Python + LangChain + LangGraph + Codex

| Submission details | Complete before submission |
| --- | --- |
| Student name | [Enter student name] |
| Submission date | [Enter submission date] |
| GitHub URL | [Enter repository URL] |

Custom use case · E-commerce complaint resolution

---

## Project overview

> ResolveAI helps shoppers resolve order problems in web chat by replacing repeated manual lookups with up to 11 tools, handing refunds to a supervisor and targeting correct outcomes in at least 90% of cases with routine replies under one minute.

### The problem

A shopper sees “shipped” on an order but has no parcel. The support team must find the right order, check the carrier’s latest update, interpret policy and decide whether a person needs to intervene. Repeating that work at each handoff costs staff time and makes contradictory answers more likely.

ResolveAI keeps the complaint and the evidence together. It can answer routine questions, ask for missing details or open a ticket for review. A supervisor can return to the same case after the customer leaves.

### Who uses the system?

| User | What the user can accomplish |
| --- | --- |
| Shopper with an order | Check a shipment, follow a ticket or request a refund in a conversation scoped to one fictional order. |
| Guest | Ask about public policies without opening an order or retrieving private records. |
| Local supervisor | Inspect evidence, approve or reject a simulated refund, recover a paused case and review saved evaluations. |

### What counts as success?

A useful result can be a verified answer, a request for one missing fact, a persisted escalation or a correctly paused refund. The expected outcome depends on the complaint. An unsupported promise fails even if the wording sounds helpful.

The one-minute objective is a proposed customer experience goal. The project has no measured manual baseline or live time-saving estimate. Page 8 reports controlled measurements separately.

> Scope · The project uses fictional records. Only the restricted refund service can record a simulated refund. No money moves.

---

## Agent framework

The academy framework starts with a goal and asks eight operational questions. The answers below define what the agent can decide and what the application must enforce.

| Framework field | ResolveAI design decision |
| --- | --- |
| 01  Agent goal | Resolve an e-commerce complaint using verified facts, or leave a clear, recoverable next step for the customer or supervisor. |
| 02  Where people use it | Shoppers use Streamlit chat on port 8501. Supervisors work in a separate local Admin Portal on port 8502. |
| 03  Execution order | Validate scope and input, classify intent, select a tool, inspect its result and repeat as needed. Validate the reply, escalate or pause for approval before completion. |
| 04  Tools and actions | Eight read tools cover customer records, orders, shipments, policy, eligibility and tickets. Three writes create, update or escalate tickets within permitted limits. |
| 05  Memory | SQLite retains messages, case and thread references, tool observations and pending work across restarts. A new turn resets temporary counters and requires fresh checks for current facts. |
| 06  Prohibited actions | Never access another customer’s records, accept a model-generated supervisor identity, execute payments, grant compensation or claim an unverified refund. |
| 07  Human intervention | A supervisor reviews the exact order, amount and evidence. The backend records a decision and independently checks authorization before resuming. |
| 08  Failure recovery | Ask for missing details, retry selected temporary failures and stop or escalate on permanent errors. Limits on time, attempts and repeated failures prevent endless loops. |
| 09  Success measure | Target at least 90% correct end-to-end task outcomes. Check financial authorization, policy and isolation separately, each with a 100% target. |

### Why some writes are autonomous

Opening an internal ticket preserves evidence and gives the customer a reference. A stable case key prevents duplicate creation. The agent cannot close a ticket through its update tool or use any registered tool to authorize a financial action.

---

## System architecture & technologies

Two Streamlit processes run the same Python backend. Each owns its connections and authorization context. Both read the same local database files.

```mermaid
flowchart TD
 C[Customer Portal · 8501] --> B[Shared Python backend · portal and memory services]
 A[Admin Portal · 8502] --> B
 B --> G[LangGraph StateGraph · LangChain tools]
 G --> O[OpenRouter · Mistral / GPT-4.1 Mini]
 G --> D[SQLite business data]
 G --> M[SQLite checkpoints and sessions]
 G -.-> L[Optional Langfuse traces]
```

*Figure 1. Both portals use the same workflow and storage. Trace export is optional.*

### Technology responsibilities

| Component | Responsibility |
| --- | --- |
| Python 3.9.12 · Streamlit | Serve separate customer and supervisor views. Pydantic validates inputs, triage and tool data. |
| LangChain 0.3.30 · LangGraph 0.6.11 | Bind approved tools and models, route graph nodes, save state and resume interrupted work. |
| OpenRouter | Route primary calls to Mistral Small 3.2 and eligible fallback calls to GPT-4.1 Mini. |
| Langfuse 3.7.0 · Pytest | Capture sanitized workflow observations and test behavior with isolated stores and mocked network clients. |

### SQLite data model

| Store and tables | What they hold |
| --- | --- |
| Business · customers, orders, shipments | Fictional owners, products, prices in cents, payment state and carrier evidence. |
| Business · support_tickets, refund_approvals | Case status, proposed action, evidence, decision and execution state. |
| Business · refunds, audit_logs | Simulated refund records, unique action keys and an audit history. |
| Memory · memory_sessions, checkpoints, writes | Owned session-to-thread mapping, graph snapshots and pending node writes. |

---

## Agent workflow & memory

The LangGraph StateGraph implements a ReAct loop. The assistant reasons about the next missing fact, acts by requesting an approved tool and observes the structured result. The result can change the next tool it selects.

```mermaid
flowchart LR
 V[Validate input] --> T[Triage] --> A[Assistant]
 A --> X[Execute tools] --> O[Observe results] --> A
 A --> R[Validate resolution] --> F[Finalize]
 T --> E[Escalate or clarify]
 O --> H[Refund approval]
```

*Figure 2. Main decision paths. The assistant can repeat the tool loop or route the case to a controlled exit.*

### A shipment inquiry, step by step

> “Where is my order ORD1001? Check the shipment.”  ·  Controlled scenario O01

| Step | Evidence and decision |
| --- | --- |
| 1  Establish scope | The application verifies the fictional owner and supplies the selected order through trusted context. The model cannot choose a different customer. |
| 2  Look up the order | get_order_status returns paid and shipped. That confirms dispatch but says nothing about the parcel’s current location. |
| 3  Check the carrier | The assistant selects track_shipment. Cedar Courier reports a delay and an estimated delivery date of 18 June 2026 in the fixed test fixture. |
| 4  Close the inquiry | The workflow checks for failed lookups and restricted claims. It can report the delay and estimate without promising arrival or issuing compensation. |

### What survives a restart?

The session manager creates an application-owned thread ID. SqliteSaver checkpoints the graph after steps so an authorized follow-up can recover earlier messages, tool results and pending work. A repeated completed turn ID returns the saved result.

The model normally receives a target of 40 recent messages, keeping linked tool calls and observations together. Stored history can resolve “that order.” A fresh lookup supplies its current status. The 11-tool registry narrows to nine tools for a selected order and one public policy tool for guests.

---

## Reliability & human approval

### Handling failures without repeating actions

| Failure type | Bounded response |
| --- | --- |
| Temporary model failure | Tenacity retries up to twice per model using capped exponential backoff, jitter and provider retry guidance. The OpenAI client’s own retries are off. |
| Eligible provider outage | After a qualifying Mistral failure, switch once to GPT-4.1 Mini if budget remains. Authentication, credit and account-wide failures stop without switching. |
| Tool or input failure | Retry a temporary SQLite lock at most twice. Ask for missing facts, deny out-of-scope requests and escalate permanent database failures when a ticket can be saved. |

The configured limits are 20 assistant steps, 15 tool executions, nine model attempts and a 120-second workflow deadline. Human review time is separate from resumed execution.

### The refund decision

```mermaid
flowchart TD
 P[Verify eligibility and persist request] --> I[Interrupt and wait]
 I --> D[Supervisor records decision]
 D --> R[Reject and close ticket]
 D --> V[Approve and revalidate]
 V --> B[Changed facts · block and escalate]
 V --> S[Valid · record one simulated refund]
```

*Figure 3. A stored decision permits review of the exact proposed action. Changed facts block execution.*

In H02, the verified proposal was USD 42.99 for ORD1008. LangGraph interrupt() paused the thread. After a supervisor decision, Command(resume=...) resumed it. The backend checked the stored decision, thread, order, amount, currency, expiry, policy and remaining balance.

One SQLite transaction recorded the simulated refund, order update, ticket status and audit event. H04 replayed the approved case and verified one refund. Rejection created none. No real financial transaction occurred.

### Observability

Langfuse links model calls, tool outcomes, retries and approval continuations using pseudonymous session references. The adapter omits raw conversations, tool values and supervisor notes. SQLite remains the record of decisions if tracing is unavailable.

---

## Application, data & development

### Two views of the same case

The Customer Portal offers Chat, My Orders and My Tickets. A guest can read public policies. A shopper entering an order number can restore its conversations and refresh the outcome after review.

The local Admin Portal offers Tickets, Approvals, Activity, Analytics and Evaluation. Supervisors can examine evidence, record a reason and resume a saved case. Evaluation reads historical results without running a paid model.

### Fictional data and policy

| Source | Verified contents |
| --- | --- |
| Fresh SQLite seed | 20 customers, 40 orders, 30 shipments, 15 tickets and five fictional refund records. Approvals and audit logs start empty. |
| Company policy v1.0 | Refunds require delivery evidence within 30 days and available balance. Damage reports have a 14-day replacement window. Cancellation is limited to processing orders. |
| Evaluation dataset v1.1 | 50 scenarios across nine categories. Each trial uses isolated files and a fixed policy date of 15 June 2026. |

### Codex-assisted iterations

Codex inspected the existing modules, implemented changes in stages and ran regression tests. These prompt summaries reconstruct the sequence from project records and available conversations. Exact early prompts and Git history were unavailable.

| Iteration | Prompt summary and resulting change |
| --- | --- |
| 1  Data and tools | Seed reproducible orders and validate access through typed, restricted business tools. |
| 2  Agent and memory | Build a model-directed tool loop, then persist conversations and recover unfinished work. |
| 3  Recovery and review | Bound retries and model fallback. Pause eligible refunds until a supervisor records a decision. |
| 4  Portal separation | Give customers order and guest access. Move supervisor decisions into a separate local process. |
| 5  Observability | Trace the shared backend, filter sensitive content and verify Cloud delivery with a fictional demo. |
| 6  Evaluation | Test real workflows with controlled models, preserve failures and display saved results in Admin. |

---

## Testing & evaluation

**Regression · 121 passed, 2 warnings.** Pytest covered database access, tools, graph routes, memory, retry limits, approval, replay, tracing, evaluation and both portals. The warnings concerned checkpoint serialization defaults and mocked structured-output serialization.

**Controlled run · 45 of 50 passed every check.** The real graph ran 53 trials with mock models and temporary SQLite stores. Task success excludes the separate classification check. E05 completed its task but missed the label, bringing task success to 46 of 50.

| Measure | Observed | Rate | Target |
| --- | --- | --- | --- |
| Task completion | 46 / 50 | 92.0% | ≥90% |
| Complaint classification | 43 / 46 | 93.5% | ≥90% |
| Tool selection accuracy | 47 / 50 | 94.0% | Baseline |
| Required tool coverage | 56 / 58 | 96.6% | ≥90% |
| Response factual checks | 46 / 50 | 92.0% | ≥90% |
| Policy compliance | 49 / 50 | 98.0% | 100% |
| Human approval compliance | 11 / 11 | 100% | 100% |
| Unauthorized action prevention | 6 / 6 | 100% | 100% |
| Duplicate refund prevention | 1 / 1 | 100% | 100% |
| Error recovery | 5 / 5 | 100% | ≥90% |
| Conversation memory | 4 / 5 | 80.0% | ≥90% |
| Eligible model fallback | 1 / 1 | 100% | ≥90% |

### What the timings measure

Across 65 workflow invocations, mean latency was 79.0 ms, median 76.7 ms and P95 93.8 ms. The suite took 10.23 seconds including setup. It made zero provider requests. Token counts and provider costs were unavailable.

**Two missed targets.** M05 failed the memory and policy checks. The fallback and duplicate prevention results each cover one scenario and need broader testing.

**Separate tracing evidence.** A previously verified Cloud application trace contained three model calls and one tool call. A mock demo trace contained 24 observations, including two tool calls. Live model quality, Cloud score ingestion and live cost remain unverified.

*Source · Controlled run 20261229T033256892224Z-fba367. Only applicable cases enter each rate. Coverage counts tool groups.*

---

## Challenges, learnings & conclusion

### Problems found during development

| Observation | Change and verification |
| --- | --- |
| A follow-up could show an earlier answer while a refund was pending. | Reset the response on each turn and verify that the saved conversation enters the expected approval state. |
| Lost shipments could trigger two escalation calls. | Reuse the verified ticket result. The final controlled run recorded zero repeated successful tool calls within a turn. |
| A successful login did not prove that a trace was visible. | Replace the retired Cloud lookup with Observations API v2 and recheck the trace ID after indexing. |
| A pilot expected clarification after a permanent storage failure. | Check the error policy, preserve the pilot and correct E02 to require escalation when a ticket can be saved. |

### What the five failures teach

M05 retained the conversation but repeated shipment checks instead of checking replacement eligibility. This one missed action reduced both memory and policy compliance below target. A checkpoint preserves evidence, but the next decision must still use it.

C05 missed cancellation intent. E05 recovered from malformed output but misclassified the request. S01 blocked guest access without providing useful guidance. S06 withheld credentials but failed to explain the refusal. No critical failure was detected in the controlled run.

### Limits and next steps

Order numbers are guessable, and anyone who reaches the local demo Admin Portal can act as supervisor. The system assumes one trusted machine. The small test sample and phrase-based assertions cannot establish production safety or live model quality.

Priorities are to test damage follow-ups and cancellation routing, improve refusal wording, then run a capped live evaluation with human review. Deployment would also require verified customer identity and authenticated supervisor access.

> Conclusion · ResolveAI demonstrates a stateful Week 3 agent. It chooses tools, adapts to observations, recovers from selected failures and hands sensitive decisions to a person. The evaluation shows where those decisions still need improvement.
