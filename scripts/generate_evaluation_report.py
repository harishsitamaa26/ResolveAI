"""Regenerate a report from saved evidence without rerunning the agent."""
import argparse
import json
from pathlib import Path
from datetime import datetime, timezone
from evaluation.report_generator import ROOT, render, summarize


def regenerate(folder):
    run = json.loads((folder / "evaluation_results.json").read_text())
    dest = folder / (
        "evaluation_report_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".md"
    )
    with dest.open("x") as out:
        out.write(render(summarize(run)))
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, help="Saved run directory (default latest)")
    folder = parser.parse_args().run
    if folder is None:
        latest = max(ROOT.glob("*/evaluation_summary.json"), default=None)
        if not latest:
            parser.error("No saved evaluations")
        folder = latest.parent
    print(regenerate(folder))
