# ResolveAI · Week 3 evidence checklist

Reviewed against *Week 3 Project Handout (Dec 2026)* and the supplied nine-page brief. ResolveAI uses the handout’s custom use-case option and Track 2. This checklist separates evidence already in the project from items the student still needs to supply.

## Report map

| Requirement | Report | Local evidence |
| --- | --- | --- |
| Identity, program and track | 1 | [DOCX](ResolveAI_Week3_Project_Report.docx) and [Markdown](ResolveAI_Week3_Project_Report.md) |
| User, surface, manual work, autonomous action, human handoff and proposed measures | 2 | Agent one-liner and objectives. No quantified manual savings claimed. |
| Goal plus eight framework questions | 3 | Goal, surface, sequence, actions, memory, prohibitions, human intervention, failure handling and success |
| Track 2 system and data model | 4 | [Architecture and tool inventory](ResolveAI_Architecture.md) |
| Dynamic action, state and conditional routing | 5 | [Workflow](agent_workflow.md), [persistent memory](memory_architecture.md) and O01 |
| Tool failure, handoff and approval | 6 | [Human review](human_approval.md), [tracing](observability.md), H02–H06 and E01–E05 |
| Data, coding prompts and iterations | 7 | [Development log](ResolveAI_Development_Log.md), [dataset](../data/evaluation_dataset.json) and [policies](../data/company_policies.json) |
| Measured completion and limitations | 8 | [Run summary](../reports/evaluation/20261229T033256892224Z-fba367/evaluation_summary.json), [case evidence](../reports/evaluation/20261229T033256892224Z-fba367/evaluation_results.json) and [method](evaluation.md) |
| Challenges, lessons and next steps | 9 | [Pilot results](../reports/evaluation/pilot-20261229T031727005096Z-273bad/evaluation_results.json) and [controlled report](../reports/evaluation/20261229T033256892224Z-fba367/evaluation_report.md) |

## Verified locally

- [x] Both portal entry points, the graph, tool registry, schema, approval safeguards, configuration and test coverage were inspected.
- [x] The framework includes all nine named entries, including the goal.
- [x] A temporary seeded database confirmed counts and the O01 example. The registry returned 11 tools for the broader backend and nine for a selected order.
- [x] The fresh regression suite passed 121 tests with two warnings. Run `.venv/bin/python -m pytest -q` from the project root to reproduce.
- [x] The latest saved controlled run used 50 scenarios, 53 trials and zero provider calls. Its five failures and two missed targets remain visible.
- [x] Prior Cloud readback verified application and demo traces. The report excludes private trace links. Score linkage was tested locally.
- [x] DOCX layout, headings, figure captions, table content, page numbers, internal evidence links and document text were checked locally.

## Student actions before submission

- [ ] Fill in the student name, submission date and GitHub URL on the cover. Replace placeholders in the Markdown copy if sharing it.
- [ ] Confirm the deadline with the academy. The handout places a January 2026 final deadline before the December 2026 milestone and gives a weekday that conflicts with the calendar. No corrected date is assumed.
- [ ] Convert the DOCX to the requested Google Doc, inspect all nine pages in print layout and verify reviewer access. Conversion or a long repository URL can change line wrapping.
- [ ] Record a live walkthrough of five minutes or less. Show the application, explain the build and Codex’s contribution, then demonstrate the final result. Use fictional data and avoid showing credentials or internal notes.
- [ ] Review the code archive for private files, local databases, environments and personal details. Publish the approved code to GitHub and check reviewer access. The current working folder supplies no Git commit identifier.
- [ ] Provide the Google Doc, video and GitHub links through the handout’s submission form. Nothing has been posted or submitted on the student’s behalf.

## Suggested five-minute walkthrough

| Time | Demonstration |
| --- | --- |
| 0:00–0:40 | State the user problem, the custom use case and why sensitive actions require a person. |
| 0:40–1:25 | Use a fictional order to show the distinction between order and carrier status. |
| 1:25–2:40 | Demonstrate a pending request, review the exact amount, record a decision and refresh the customer outcome. Use an eligible fixture. |
| 2:40–3:30 | Show a saved retry example and explain how the thread survives a restart. |
| 3:30–4:25 | Show Admin Evaluation. Explain the M05 failure and distinguish simulated results from live model performance. |
| 4:25–5:00 | Explain how Codex helped isolate defects and which safeguards would be needed before deployment. |

## Evidence limits

The model configuration is implemented. No saved live evaluation establishes model accuracy, cost, latency or the proposed one-minute target. Cloud receipt of evaluation scores, production authentication and production-scale recovery remain unverified. Real payments are intentionally excluded.
