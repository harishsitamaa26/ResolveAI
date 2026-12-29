"""Run offline by default. Only --mode live can spend OpenRouter credits."""
import argparse
from pathlib import Path
import re

from evaluation.report_generator import ROOT, save
from evaluation.runner import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=["mock", "live"],
        default="mock",
        help="Live defaults to ten representative cases",
    )
    parser.add_argument(
        "--scenario", action="append", default=[], dest="ids", help="Scenario ID, repeatable"
    )
    parser.add_argument(
        "--category", action="append", default=[], dest="categories", help="Category, repeatable"
    )
    parser.add_argument("--limit", type=int, help="Maximum selected cases")
    parser.add_argument("--max-calls", type=int, default=60, help="Shared live attempt cap (default 60)")
    parser.add_argument("--attempts", type=int, default=9, help="Maximum attempts per turn (1–30)")
    parser.add_argument(
        "--seconds", type=int, default=600, help="Stop starting cases after this run budget"
    )
    parser.add_argument(
        "--export-langfuse",
        dest="export",
        action="store_true",
        help="Opt into external traces and scores",
    )
    parser.add_argument("--output", type=Path, default=ROOT, help="Parent directory for new run")
    parser.add_argument("--pytest-log", type=Path, help="Attach counts from an existing pytest summary")
    args = vars(parser.parse_args())
    root = args.pop("output")
    log = args.pop("pytest_log")
    if log:
        summary = re.findall(
            r"\d+ (?:passed|failed|skipped|errors?|warnings?)\b",
            (log.read_text().splitlines() or [""])[-1],
        )

    try:
        result = run(**args)
    except ValueError as exc:
        parser.error(str(exc))
    if log:
        result["meta"]["regression"] = ", ".join(summary)
    dest = save(result, root)
    print(dest)
    for row in result["rows"]:
        if row["status"] != "passed":
            print(
                row["id"],
                row["status"],
                row.get("reason") or [k for k, v in row["checks"].items() if not v],
            )
    print(
        sum(r["status"] == "passed" for r in result["rows"]),
        "of",
        len(result["rows"]),
        "passed all checks",
    )


if __name__ == "__main__":
    main()
