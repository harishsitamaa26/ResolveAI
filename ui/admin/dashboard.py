import streamlit as st

from ui.shared import components, support_tickets
from ui.admin import agent_execution, analytics, approval_panel, evaluation


def render(portal):
    metrics = portal.analytics()
    components.cards(metrics)
    page = components.navigation(["Tickets", "Approvals", "Activity", "Analytics", "Evaluation"])
    if page == "Tickets":
        support_tickets.render(portal)
    elif page == "Approvals":
        approval_panel.render(portal)
    elif page == "Evaluation":
        evaluation.render()
    elif page == "Analytics":
        analytics.render(metrics)
    else:
        sessions = portal.sessions()
        if not sessions:
            st.info("No saved conversations.")
            return
        selected = st.selectbox("Recent conversations", sessions,
                                format_func=lambda s: f"{s['customer_id']} · {s['session_id']} · {s['status']}")
        summary = portal.activity(selected["session_id"], selected["customer_id"])
        left, right = st.columns(2)
        with left:
            agent_execution.render(summary)
        with right:
            st.subheader("Execution events")
            st.json(summary["events"], expanded=False)
            st.json(summary["recovery_events"], expanded=False)
