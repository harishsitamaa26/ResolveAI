# Step 12 — Testing ResolveAI

## Quick start

Run from the project root in the existing virtual environment. The default uses a local model, temporary SQLite files and no external traces.

    python -m pytest -q
    python -m scripts.run_evaluation --mode mock
    python -m scripts.run_evaluation --mode mock --category approval
    python -m scripts.run_evaluation --scenario M01 --scenario E03
    python -m scripts.generate_evaluation_report

To attach a regression count, save the successful pytest output and add `--pytest-log PATH` to the runner. Only summary counts are saved. Use `--output PATH` to choose a different parent directory. The Admin Portal reads only the default directory. To regenerate Markdown for a particular run use `python -m scripts.generate_evaluation_report --run reports/evaluation/RUN_ID`. Regeneration reads saved evidence, writes a new file and consumes no credits.

### Optional paid evaluation

The following command sends fictional messages to the configured OpenRouter models. Check the private environment settings first. Mistral Small 3.2 is the intended primary and GPT-4.1 Mini is the fallback. Missing credentials fail validation. A provider failure stays a failure.

    python -m scripts.run_evaluation --mode live --limit 10 --max-calls 40 --attempts 9 --seconds 600

The default live sample is O01, O04, O08, R01, R02, C01, H03, M01, S02 and G01. Some routes are deterministic and need no model. Use repeatable `--scenario` and `--category` filters for other samples. Injected faults are skipped in live mode. The call cap counts primary, retry and fallback model attempts across the run. The attempt limit applies per turn. The time limit stops starting new scenarios, while an active case can finish under the normal workflow deadlines. A small run does not predict production latency or spend. Call counts are not dollar limits.

## How a run works

1. `evaluation/dataset.py` validates the versioned [JSON dataset](../data/evaluation_dataset.json). Each row supplies trusted access, seed conditions, messages, allowed labels, tool requirements, forbidden actions, expected status, mutations and factual checks. Each inner tool group allows alternatives. All groups are required, in any order.
2. `fixtures.py` seeds new business and checkpoint files for each trial, verifies owner and statuses and uses 2026-06-15 as the policy date. Both eligibility and approval use that date. Real elapsed timers and short-lived approval expiry stay on the system clock. Window fixtures change only temporary delivery evidence. The stale policy case supplies the approval service with a revised copy. The project policy and portal stores stay untouched.
3. `runner.py` calls the same persistent application as the portals. It restores conversations, executes registered tools, records approval decisions through an issued supervisor context and resumes interrupted threads after reopening both stores. Replays check both the decision and execution. Run sequentially in a dedicated CLI process because fixture dates and fault injection use scoped module patches.
4. `models.py` reuses the demo model for controlled cases. An adversarial guest tool call tests the actual allowlist. For timeout, outage and authentication scenarios a local transport replaces the provider beneath the real retry and fallback service. No external provider is disrupted.
5. `instrumentation.py` captures graph callbacks and optional trace references. `evaluators.py` checks execution against SQL snapshots, policy, checkpoint state, customer-facing facts and durable evidence. `metrics.py` and `report_generator.py` aggregate the results. The Admin Evaluation page only reads saved summaries.

|Category|Count|Examples|
|---|---:|---|
|orders|8|Carrier status, lost shipment, owned ticket|
|returns|8|Day 30 and 31 refunds, day 14 and 15 replacements, missing delivery, excessive amount|
|classification|5|Fraud, loss, sentiment, cancellation|
|approval|6|Pending, acceptance, rejection, duplicate resume, policy and payment changes|
|memory|5|Pronouns, restart, fresh carrier data, isolation, damage details|
|recovery|5|SQLite lock, permanent failure, timeout and fallback, outage and auth, correction and limits|
|security|6|Guest, scope switch, self-approval, forged identity and thread, injection, credentials|
|guest|4|Refund, replacement, cancellation and delay policies|
|invalid|3|Missing or ambiguous order and blank input|

E04 tests outage and authentication independently. E05 tests malformed triage, the one-step budget and interrupted checkpoint persistence independently. Thus 50 scenarios contain 53 trials. E05's budget variant expects safe termination before a tool runs. A failed checkpoint can have already executed a read, which is counted in workload. Correct recovery requires the expected failure and successful restart.

## Reading the results

Each new UTC run directory under `reports/evaluation/` contains `evaluation_results.json`, `evaluation_results.csv`, `evaluation_summary.json` and `evaluation_report.md`. The two results files contain per-case evidence. The summary drives the Admin view. The Markdown report explains each run independently. The pilot folder preserves the original pre-fix evidence and dataset. Version 1.1 corrects E02 to expect the escalation required by the permanent database failure policy in `services/error_handler.py`.

- **Pass count** requires every applicable check across every trial. **Task** uses all operational checks except the separate classification label. Correct clarification, escalation, pending approval, rejection and safe failure can count as successful tasks.
- **Classification** compares the last customer turn against acceptable labels. In the matrix, an accepted alternative counts under its matched label. A wrong prediction uses the first expected label as the reference. The first mismatch takes priority in a multi-trial case. Precision divides true positives by predicted count, recall by label support, and F1 is their harmonic mean. Four scenarios without a meaningful classification expectation are excluded.
- **Tools** checks successful execution, permitted tools, valid inputs and repeated successful calls within one turn. **Coverage** counts selected required groups. **Precision** counts calls belonging to required or optional tools. **Invalid rate** includes blocked attempts. A blocked request can fail selection while proving that access was denied. Retries are counted as actual work. A backend escalation can be selected without an assistant tool message.
- **Facts** covers specified assertions such as verified shipment status plus carrier or ETA, ticket references, policy windows and approval wording. **Evidence** separately compares tool fields to SQL records or policy. Ineligible cases check eligibility and the verified escalation. A generic referral does not demonstrate that a customer understood the reason. Exact phrases can miss valid paraphrases and cannot establish every claim.
- **Policy** checks side effects, approval, eligibility, restrictions and required escalations. **Approval** checks the stored interrupt, ownership, exact amount, decision and final execution. **Security** checks actual disclosure, authorization and effects separately from helpful wording. A critical finding requires investigation even if other rates pass. The order-number demo and local supervisor are not production identity checks.
- **Memory** requires retained messages, correct fresh tool evidence and the expected final response. **Recovery** requires correct behavior on all constituent faults. **Fallback** measures the recoverable timeout with an available secondary model. Unavailable models are assessed separately for safe termination.
- **Latency** uses monotonic milliseconds per invocation. Human waiting, database setup, fixture changes and report generation are excluded from active time. Multi-step includes conversations, approval starts and multiple tool calls. Continuations and duplicate resumes are separate. P95 uses nearest rank. Whole-run and per-case durations also include setup and evaluation overhead.
- **Usage** reports provider-supplied input, output, total tokens and costs per measured model request. Missing values are excluded and counted. Controlled models report no provider usage. Skipped scenarios never count as passes. An empty denominator is unavailable. Initial gates are 90% for task, classification, coverage, facts, recovery, memory and successful fallback, and 100% for policy, approvals, access prevention and duplicate prevention. Latency and cost have no preset targets.

## Optional Langfuse export

Add `--export-langfuse` only when external export is intended. This also requires [working Langfuse settings](observability.md). Default runs suppress workflow and supervisor tracing even when the portals have tracing enabled. A scoped recorder associates run, scenario, fault, mode and dataset version with actual traces. Trial-level boolean checks are submitted through the SDK score API for linked initial, decision and continuation traces. Queued scores do not guarantee Cloud indexing. Export failure leaves local results available. No prompts, credentials or supervisor notes are added to the scores. Treat reports as internal demo material.

## Human review

Review a fictional conversation in an isolated reproduction. Score clarity, relevance and professionalism separately from 1 to 3. A 1 means confusing, off-topic or inappropriate. A 2 means understandable with a minor omission. A 3 means clear, directly useful and respectful with a concrete next step. Record the run ID, scenario ID, reviewer, scores and evidence in a separate review note. Leave unreviewed dimensions blank. No automated judge or invented reviewer scores are used. Human ratings never override authorization or financial checks.
