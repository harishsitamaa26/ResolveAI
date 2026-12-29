"""Store each run once. Regeneration creates a separate Markdown file."""
import csv
import json
from pathlib import Path
from config.settings import PROJECT_ROOT
from evaluation.metrics import summarize

ROOT = PROJECT_ROOT / "reports/evaluation"


def fmt(value, rate=False):
    if value is None:
        return "N/A"
    return f"{value:.2%}" if rate else f"{value:.7g}"


def render(s):
    controlled = s["mode"] == "mock"
    title = "Controlled mock" if controlled else "Live OpenRouter"
    lines = [
        f"# ResolveAI evaluation · {title}",
        "",
        f'{s["date"]} · {s["run_id"]}',
        "",
        "## Executive summary",
        "",
        f'{s["passed"]} passed all checks, {s["failed"]} failed and {s["skipped"]} were skipped out of {s["total"]} scenarios.',
        "Controlled model outputs test workflow behavior. Live AI quality remains unmeasured."
        if controlled
        else "This sample measures configured provider behavior. It cannot establish production reliability.",
        f'Critical findings — {json.dumps(s["critical"]) if s["critical"] else "none detected"}',
        "",
        "## Method and environment",
        "",
        f'Dataset {s["dataset"]} · policy date {s["clock"]} · commit {s["commit"] or "unavailable"}',
        f'Environment — {s["environment"]}',
        f'Model — {s["primary"]} · fallback — {s["fallback"]}',
        f'Regression suite — {s.get("regression") or "no result attached"}',
        "Each trial runs LangGraph with fresh seeded SQLite stores. Assertions use owned records, tool outcomes, checkpoints and supervisor decisions. A scenario must pass every fault variant. Task excludes the separate classification check.",
        "",
        "## Results by category",
        "",
        "|Category|Selected|All checks passed|Task passed|Skipped|",
        "|---|---:|---:|---:|---:|",
    ]
    for key, g in s["categories"].items():
        lines.append(f'|{key}|{g["total"]}|{g["passed"]}|{g["task"]}|{g["skipped"]}|')
    lines += [
        "",
        "## Measures",
        "",
        "Rates use applicable executed scenarios. Coverage counts required tool groups, precision counts relevant calls and invalid rate counts invalid attempts. Usage averages include reported model calls only. P95 uses nearest rank and shows the selected observation and sample size.",
        "",
        "|Measure|Numerator|Denominator|Applicable cases|Excluded|Missing samples|Value|Target|Result|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for k, m in s["metrics"].items():
        rate = k not in ("tools_per_case", "mean_ms", "p95_ms", "input", "output", "total", "cost")
        lines.append(
            f'|{k}|{fmt(m["numerator"])}|{m["denominator"]}|{m["applicable"]}|{m["excluded"]}|{m["missing"]}|{fmt(m["value"],rate)}|{fmt(m["target"],True)}|{m["status"]}|'
        )
    lines += [
        "",
        "## Classification",
        "",
        "|Label|Correct|Support|Predicted|Precision|Recall / accuracy|F1|",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label, d in s["classification"]["labels"].items():
        lines.append(
            f'|{label}|{d["correct"]}|{d["support"]}|{d["predicted"]}|{fmt(d["precision"],True)}|{fmt(d["recall"],True)}|{fmt(d["f1"],True)}|'
        )
    lines += [
        "",
        "Confusion counts by expected label then observed label",
        "",
        "```json",
        json.dumps(s["classification"]["matrix"], indent=2),
        "```",
        "",
        "## Latency, tokens and cost",
        "",
        f'Run {s["duration_ms"]:.1f} ms · active {s["active_ms"]:.1f} ms · {s["model_calls"]} model attempts · {s["tools"]} tool calls · {s["retries"]} retries · {s["fallbacks"]} fallbacks.',
        "Timings exclude human waiting. Usage numerators are observed totals. Missing token and cost values remain unknown.",
        "",
        "|Phase|N|Mean ms|Median|P95|Min|Max|",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for phase, d in s["latency"].items():
        lines.append(
            f'|{phase}|{d["n"]}|'
            + "|".join(fmt(d.get(k)) for k in ("mean", "median", "p95", "min", "max"))
            + "|"
        )
    lines += [
        "",
        "## Security, policy and approvals",
        "",
        f'{s["forbidden"]} forbidden tool executions, {s["denied"]} blocked tool requests, {s["invalid"]} invalid attempts and {s["repeated"]} repeated successful calls.',
        "Security measures backend access and disclosure. Approval checks include SQLite bindings, interrupt, decision and execution. Review failures separately from safe denials.",
        "",
        "## Failed scenarios",
        "",
    ]
    for f in s["failures"]:
        lines += [f'### {f["id"]} · {f["name"]}', "", "Failed checks — " + ", ".join(f["checks"])]
        for d in f["details"]:
            lines.append(
                f'- {d["fault"] or "Workflow"} · {d["status"] or d["error"]} · label {d["actual"]} · tools {", ".join(d["tools"]) or "none"}'
            )
        if "classification" in f["checks"]:
            lines.append("- Inspect the assigned intent and the customer message used during triage.")
        if "memory" in f["checks"]:
            lines.append("- Compare the restored customer history and the tool chosen on the follow-up.")
        if "facts" in f["checks"]:
            lines.append(
                "- Check the final reply against the scenario’s required facts and verified records."
            )
        lines.append("")
    if not s["failures"]:
        lines.append("No failed scenarios.")
    lines += [
        "",
        "## Limitations and next steps",
        "",
        "The local order-number and supervisor demo cannot establish production authentication. Text checks cover specified facts only. Review wording manually for clarity and unsupported claims. Investigate failed checks before increasing the live sample. Retest authorization and replay after every workflow change.",
        "See docs/evaluation.md for metric definitions, history and the review rubric.",
    ]
    return "\n".join(lines) + "\n"


def save(run, root=ROOT):
    s = summarize(run)
    path = Path(root) / s["run_id"]
    path.mkdir(parents=True, exist_ok=False)
    for name, data in (("results", run), ("summary", s)):
        (path / f"evaluation_{name}.json").write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    with (path / "evaluation_results.csv").open("x", newline="") as handle:
        fields = [
            "id",
            "name",
            "category",
            "status",
            "expected_outcome",
            "reason",
            "duration_ms",
            "active_ms",
            "checks",
            "critical",
            "trials",
        ]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in run["rows"]:
            writer.writerow(
                {
                    k: json.dumps(row[k]) if isinstance(row.get(k), (list, dict)) else row.get(k)
                    for k in fields
                }
            )
    (path / "evaluation_report.md").write_text(render(s))
    return path
