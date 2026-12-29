"""Read-only display. No evaluation or gateway imports."""
import json
import streamlit as st
from config.settings import PROJECT_ROOT


def render(root=PROJECT_ROOT / "reports/evaluation"):
    st.subheader("Evaluation")
    files = sorted(root.glob("*/evaluation_summary.json"), reverse=True)
    if not files:
        st.info("No saved evaluations yet.")
        return
    selected = st.selectbox("Saved run", files, format_func=lambda p: p.parent.name)
    try:
        s = json.loads(selected.read_text())
        st.caption(f'{s["date"]} · {s["mode"]} · {s["total"]} scenarios · {s["skipped"]} skipped')
        for group in [
            [
                ("task", "Task success"),
                ("policy", "Policy"),
                ("security", "Security"),
                ("approval", "Approval"),
            ],
            [("mean_ms", "Mean latency"), ("p95_ms", "P95 latency")],
        ]:
            for col, (key, title) in zip(st.columns(len(group)), group):
                value = s["metrics"][key]["value"]
                col.metric(
                    title,
                    "N/A"
                    if value is None
                    else (f"{value:.1f} ms" if key.endswith("_ms") else f"{value:.1%}"),
                )
        st.write(f'{s["failed"]} failed scenarios · {len(s["critical"])} critical cases')
        for key, issues in s["critical"].items():
            st.error(key + " · " + ", ".join(issues))
        for case in s["failures"]:
            st.text(case["id"] + " · " + case["name"] + " · " + ", ".join(case["checks"]))
    except (KeyError, OSError, ValueError, TypeError, AttributeError):
        st.warning("This saved evaluation could not be read.")
