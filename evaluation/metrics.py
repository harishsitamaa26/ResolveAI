"""Rates exclude skipped and non-applicable cases. A failed check stays in scope."""
from collections import Counter, defaultdict
from math import ceil
from statistics import median

TARGETS = dict(
    task=0.9,
    classification=0.9,
    coverage=0.9,
    facts=0.9,
    policy=1.0,
    approval=1.0,
    security=1.0,
    duplicate=1.0,
    recovery=0.9,
    memory=0.9,
    fallback=0.9,
)


def metric(numerator, denominator, applicable, total, target=None, missing=0, value=None):
    if value is None and denominator:
        value = numerator / denominator
    status = (
        "unavailable"
        if value is None
        else "baseline"
        if target is None
        else ("pass" if value >= target else "fail")
    )
    return dict(
        numerator=numerator,
        denominator=denominator,
        applicable=applicable,
        excluded=total - applicable,
        missing=missing,
        value=value,
        target=target,
        status=status,
    )


def latency(values):
    vals = sorted(values)
    n = len(vals)
    if not n:
        return {"n": 0}
    return dict(
        n=n,
        mean=sum(vals) / n,
        median=median(vals),
        p95=vals[ceil(0.95 * n) - 1],
        min=vals[0],
        max=vals[-1],
    )


def classification(rows):
    matrix = defaultdict(Counter)
    for row in rows:
        labels = row["expected"]
        if not labels:
            continue
        # One observation per scenario. A failing variant takes precedence.
        actuals = [t.get("actual", "unavailable") for t in row["trials"]]
        actual = next((v for v in actuals if v not in labels), actuals[0])
        matrix[actual if actual in labels else labels[0]][actual] += 1
    scores = {}
    for name in sorted(set(matrix).union(*matrix.values())):
        tp = matrix.get(name, {}).get(name, 0)
        truth = sum(matrix.get(name, {}).values())
        predicted = sum(c.get(name, 0) for c in matrix.values())
        scores[name] = dict(
            correct=tp,
            support=truth,
            predicted=predicted,
            precision=tp / predicted if predicted else None,
            recall=tp / truth if truth else None,
            accuracy=tp / truth if truth else None,
            f1=2 * tp / (truth + predicted),
        )
    return dict(matrix=dict(matrix), labels=scores)


def summarize(run):
    rows = run["rows"]
    total = len(rows)
    used = [r for r in rows if r["status"] != "skipped"]
    trials = [t for r in used for t in r["trials"]]
    metrics = {}
    for key in [*TARGETS, "tools", "database", "eligibility", "status", "evidence"]:
        if key == "coverage":
            continue
        answers = [r["checks"][key] for r in used if key in r["checks"]]
        metrics[key] = metric(sum(answers), len(answers), len(answers), total, TARGETS.get(key))
    for key, top, bottom in [
        ("coverage", "covered", "required"),
        ("precision", "relevant", "selected"),
        ("invalid_rate", "invalid", "attempted"),
    ]:
        stats = [t["tool_stats"] for t in trials if t.get("tool_stats", {}).get(bottom)]
        applicable = sum(any(t.get("tool_stats", {}).get(bottom) for t in r["trials"]) for r in used)
        metrics[key] = metric(
            sum(t[top] for t in stats),
            sum(t[bottom] for t in stats),
            applicable,
            total,
            TARGETS.get(key),
            sum("tool_stats" not in t for t in trials),
        )
    phases = defaultdict(list)
    for t in trials:
        for x in t["samples"]:
            phases["all"].append(x["ms"])
            phases[x["phase"]].append(x["ms"])
    times = latency(phases["all"])
    timed = sum(bool(r["active_ms"]) for r in used)
    metrics["mean_ms"] = metric(sum(phases["all"]), times["n"], timed, total, missing=len(used) - timed)
    metrics["p95_ms"] = metric(
        times.get("p95"), times["n"], timed, total, value=times.get("p95"), missing=len(used) - timed
    )
    tools = sum(len(t["calls"]) for t in trials)
    models = sum(t["model_calls"] for t in trials)
    metrics["tools_per_case"] = metric(tools, len(used), len(used), total)
    for key in ("input", "output", "total", "cost"):
        values = [m[key] for t in trials for m in t["models"] if m.get(key) is not None]
        cases = sum(any(m.get(key) is not None for t in r["trials"] for m in t["models"]) for r in used)
        metrics[key] = metric(
            sum(values) if values else None, len(values), cases, total, missing=models - len(values)
        )
    categories = {}
    for name in sorted({r["category"] for r in rows}):
        group = [r for r in rows if r["category"] == name]
        categories[name] = dict(
            total=len(group),
            passed=sum(r["status"] == "passed" for r in group),
            skipped=sum(r["status"] == "skipped" for r in group),
            task=sum(r["checks"].get("task", False) for r in group),
        )
    counts = Counter(r["status"] for r in rows)
    failures = [
        {
            "id": r["id"],
            "name": r["name"],
            "checks": [k for k, v in r["checks"].items() if not v],
            "details": [
                dict(
                    fault=t["fault"],
                    status=t.get("status"),
                    actual=t.get("actual"),
                    error=t.get("error"),
                    tools=[c["name"] for c in t["calls"]],
                )
                for t in r["trials"]
                if not all(t["checks"].values())
            ],
        }
        for r in used
        if r["status"] == "failed"
    ]
    return dict(
        **run["meta"],
        total=total,
        passed=counts["passed"],
        failed=counts["failed"],
        skipped=counts["skipped"],
        critical={r["id"]: r["critical"] for r in used if r["critical"]},
        failures=failures,
        metrics=metrics,
        classification=classification(used),
        categories=categories,
        latency={k: latency(v) for k, v in phases.items()},
        active_ms=sum(phases["all"]),
        tools=tools,
        model_calls=models,
        retries=sum(t.get("retries", 0) for t in trials),
        fallbacks=sum(t.get("fallbacks", 0) for t in trials),
        traces=[ref for t in trials for ref in t["traces"]],
        **{
            key: sum(t.get("tool_stats", {}).get(key, 0) for t in trials)
            for key in ("forbidden", "denied", "repeated", "invalid")
        },
    )
