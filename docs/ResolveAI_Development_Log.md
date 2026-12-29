# ResolveAI · Development log

**Mastering Agentic AI Certification · Week 3 · Track 2**

This is a reconstruction from the [project plan](project_plan.md), code, saved runs and available Codex conversations. Prompt entries are summaries. Earlier steps reflect documented implementation milestones where original prompts were unavailable. The working folder has no Git metadata, so these are neither commit dates nor a claim about the exact order of every edit.

## Iterations and supporting evidence

| Stage | Prompt summary | Implementation and evidence |
| --- | --- | --- |
| Foundation | Define the complaint workflow, protect credentials and connect a primary and fallback model. | Environment configuration and LangChain clients access OpenRouter. See [LLM tests](../tests/test_llm_service.py). |
| Data and actions | Generate fictional records and place validated tools between the model and SQLite. | The seed uses repeatable IDs. The registry binds identity to each tool. [Repository tests](../tests/test_repository.py) cover ownership. |
| Reasoning loop | Let the assistant select a different tool after it sees the first result. | [Agent tests](../tests/test_agent.py) pair tool results with call IDs and exercise conditional exits. |
| Persistence | Restore an owned conversation after restart and protect ticket writes during replay. | [Persistent memory tests](../tests/test_persistent_memory.py) exercise checkpoint recovery and isolation. |
| Recovery | Retry short-lived faults under one budget. Allow one eligible model switch. | [Retry tests](../tests/test_retry_service.py) and [classification tests](../tests/test_error_handler.py) cover bounded waits and safe termination. |
| Human review | Pause an eligible refund, persist the exact proposal and revalidate it after a decision. | [Interrupt tests](../tests/test_human_interrupt.py) and [recovery tests](../tests/test_approval_recovery.py) cover acceptance, rejection and interrupted persistence. |
| Interface | Separate customer conversations from local supervisor access while sharing business records. | [Portal tests](../tests/test_streamlit_app.py) exercise order access, guest behavior and approval round trips. |
| Observability | Instrument actual execution, preserve callbacks and prevent raw conversations from reaching telemetry. | [Tracing tests](../tests/test_observability.py) inspect captured spans, usage, session linkage and export failure behavior. |
| Trace diagnostics | Supply the missing verification scripts and find traces that were slow to appear. | Cloud authentication succeeded. The legacy read endpoint returned HTTP 410. The [verifier](../scripts/verify_langfuse.py) uses Observations API v2. A later read confirmed the demo’s 24 observations. |
| Evaluation | Use isolated fixtures and separate controlled results from paid model behavior. Preserve failed attempts. | [Evaluation tests](../tests/test_evaluation.py) cover budgets, evidence, scoring and report history. The Admin page reads saved summaries. |
| Admin verification | Investigate why the new Evaluation tab was missing. | The running server exposed four tabs. Restarting the Admin process exposed five, including Evaluation, with six metric fields. |

## What testing changed

1. A follow-up could display an old response during a refund interrupt. The new-turn initializer clears the response. M01 now reaches the pending state with the correct customer notice.
2. A carrier loss could cause the agent and escalation node to repeat a successful tool call. The node now reuses a verified escalation for the same case ticket.
3. Triage correction state could lose earlier recovery events. The node retains the count and prior events. E05 still produced an incorrect label in one controlled trial.
4. The original E02 scenario expected clarification after a permanent database failure. The error policy requires human escalation if persistence is available. Dataset 1.1 corrects the expectation. The [pilot evidence](../reports/evaluation/pilot-20261229T031727005096Z-273bad/evaluation_results.json) and [original dataset](../reports/evaluation/pilot-20261229T031727005096Z-273bad/evaluation_dataset.json) remain available.

## Verification record

The previous 106-test baseline grew to 121 tests. A fresh offline run for this report passed 121 tests with two warnings. One warning concerns a future LangGraph serialization default. The other concerns serialization of a mocked structured response.

The [latest controlled report](../reports/evaluation/20261229T033256892224Z-fba367/evaluation_report.md) records 45 complete passes and five failures. The regression run is separate because the latest evaluation contains no attached pytest summary. No paid evaluation, external publication or submission took place during documentation.
