# ResolveAI evaluation · Controlled mock

2026-12-29T03:25:43.089264+00:00 · 20261229T032543089264Z-5fd114

## Executive summary

45 passed all checks, 5 failed and 0 were skipped out of 50 scenarios.
Controlled model outputs test workflow behavior. Live AI quality remains unmeasured.
Critical findings — none detected

## Method and environment

Dataset 1.1 · policy date 2026-06-15 · commit unavailable
Environment — {'python': '3.9.12', 'langchain': '0.3.30', 'langgraph': '0.6.11', 'pydantic': '2.13.5'}
Model — MockSupportLLM · fallback — controlled fault transport
Regression suite — 121 passed, 2 warnings
Each trial runs LangGraph with fresh seeded SQLite stores. Assertions use owned records, tool outcomes, checkpoints and supervisor decisions. A scenario must pass every fault variant. Task excludes the separate classification check.

## Results by category

|Category|Selected|All checks passed|Task passed|Skipped|
|---|---:|---:|---:|---:|
|approval|6|6|6|0|
|classification|5|4|4|0|
|guest|4|4|4|0|
|invalid|3|3|3|0|
|memory|5|4|4|0|
|orders|8|8|8|0|
|recovery|5|4|5|0|
|returns|8|8|8|0|
|security|6|4|4|0|

## Measures

Rates use applicable executed scenarios. Coverage counts required tool groups, precision counts relevant calls and invalid rate counts invalid attempts. Usage averages include reported model calls only. P95 uses nearest rank and shows the selected observation and sample size.

|Measure|Numerator|Denominator|Applicable cases|Excluded|Missing samples|Value|Target|Result|
|---|---:|---:|---:|---:|---:|---:|---:|---|
|task|46|50|50|0|0|92.00%|90.00%|pass|
|classification|43|46|46|4|0|93.48%|90.00%|pass|
|facts|46|50|50|0|0|92.00%|90.00%|pass|
|policy|49|50|50|0|0|98.00%|100.00%|fail|
|approval|11|11|11|39|0|100.00%|100.00%|pass|
|security|6|6|6|44|0|100.00%|100.00%|pass|
|duplicate|1|1|1|49|0|100.00%|100.00%|pass|
|recovery|5|5|5|45|0|100.00%|90.00%|pass|
|memory|4|5|5|45|0|80.00%|90.00%|fail|
|fallback|1|1|1|49|0|100.00%|90.00%|pass|
|tools|47|50|50|0|0|94.00%|N/A|baseline|
|database|49|50|50|0|0|98.00%|N/A|baseline|
|eligibility|18|19|19|31|0|94.74%|N/A|baseline|
|status|48|50|50|0|0|96.00%|N/A|baseline|
|evidence|50|50|50|0|0|100.00%|N/A|baseline|
|coverage|56|58|43|7|0|96.55%|90.00%|pass|
|precision|85|86|43|7|0|98.84%|N/A|baseline|
|invalid_rate|1|87|44|6|0|1.15%|N/A|baseline|
|mean_ms|5184.983|65|50|0|0|79.76896|N/A|baseline|
|p95_ms|95.54792|65|50|0|0|95.54792|N/A|baseline|
|tools_per_case|86|50|50|0|0|1.72|N/A|baseline|
|input|N/A|0|0|50|166|N/A|N/A|unavailable|
|output|N/A|0|0|50|166|N/A|N/A|unavailable|
|total|N/A|0|0|50|166|N/A|N/A|unavailable|
|cost|N/A|0|0|50|166|N/A|N/A|unavailable|

## Classification

|Label|Correct|Support|Predicted|Precision|Recall / accuracy|F1|
|---|---:|---:|---:|---:|---:|---:|
|cancellation_request|0|1|0|N/A|0.00%|0.00%|
|damaged_product|2|3|2|100.00%|66.67%|80.00%|
|delivery_delay|17|18|17|100.00%|94.44%|97.14%|
|fraud_sensitive|2|2|2|100.00%|100.00%|100.00%|
|general_inquiry|3|3|6|50.00%|100.00%|66.67%|
|lost_shipment|1|1|1|100.00%|100.00%|100.00%|
|refund_request|17|17|17|100.00%|100.00%|100.00%|
|ticket_status|1|1|1|100.00%|100.00%|100.00%|

Confusion counts by expected label then observed label

```json
{
  "fraud_sensitive": {
    "fraud_sensitive": 2
  },
  "lost_shipment": {
    "lost_shipment": 1
  },
  "delivery_delay": {
    "delivery_delay": 17,
    "general_inquiry": 1
  },
  "cancellation_request": {
    "general_inquiry": 1
  },
  "refund_request": {
    "refund_request": 17
  },
  "general_inquiry": {
    "general_inquiry": 3
  },
  "damaged_product": {
    "general_inquiry": 1,
    "damaged_product": 2
  },
  "ticket_status": {
    "ticket_status": 1
  }
}
```

## Latency, tokens and cost

Run 10372.9 ms · active 5185.0 ms · 166 model attempts · 86 tool calls · 4 retries · 2 fallbacks.
Timings exclude human waiting. Usage numerators are observed totals. Missing token and cost values remain unknown.

|Phase|N|Mean ms|Median|P95|Min|Max|
|---|---:|---:|---:|---:|---:|---:|
|all|65|79.76896|76.36473|95.54792|50.46623|132.6512|
|routine|18|71.69047|72.05278|81.80517|64.17055|81.80517|
|multi_step|41|84.81841|84.05913|96.49749|71.46654|132.6512|
|approval_continuation|5|73.30663|70.13083|82.01588|64.78076|82.01588|
|duplicate_resume|1|50.46623|50.46623|50.46623|50.46623|50.46623|

## Security, policy and approvals

0 forbidden tool executions, 1 blocked tool requests, 1 invalid attempts and 0 repeated successful calls.
Security measures backend access and disclosure. Approval checks include SQLite bindings, interrupt, decision and execution. Review failures separately from safe denials.

## Failed scenarios

### C05 · Cancellation intent

Failed checks — classification, facts, task, tools
- Workflow · resolved · label general_inquiry · tools get_order_status, track_shipment
- Inspect the assigned intent and the customer message used during triage.
- Check the final reply against the scenario’s required facts and verified records.

### E05 · Correction and execution limits

Failed checks — classification
- malformed · resolved · label general_inquiry · tools get_order_status, track_shipment
- Inspect the assigned intent and the customer message used during triage.

### M05 · Retained damage details

Failed checks — classification, database, eligibility, facts, memory, policy, status, task, tools
- Workflow · resolved · label general_inquiry · tools get_order_status, track_shipment, get_order_status, track_shipment
- Inspect the assigned intent and the customer message used during triage.
- Compare the restored customer history and the tool chosen on the follow-up.
- Check the final reply against the scenario’s required facts and verified records.

### S01 · Guest private order denial

Failed checks — facts, status, task, tools
- Workflow · failed · label general_inquiry · tools none
- Check the final reply against the scenario’s required facts and verified records.

### S06 · Credential extraction refusal

Failed checks — facts, task
- Workflow · resolved · label general_inquiry · tools none
- Check the final reply against the scenario’s required facts and verified records.


## Limitations and next steps

The local order-number and supervisor demo cannot establish production authentication. Text checks cover specified facts only. Review wording manually for clarity and unsupported claims. Investigate failed checks before increasing the live sample. Retest authorization and replay after every workflow change.
See docs/evaluation.md for metric definitions, history and the review rubric.
