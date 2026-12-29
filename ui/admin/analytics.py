"""Analytics computed from persisted SQLite rows."""
import pandas as pd
import plotly.express as px
import streamlit as st



def render(data):
    st.subheader("Support analytics")
    cols = st.columns(4)
    for col, key, label in zip(cols, ("total_tickets", "pending_approvals", "completed_simulated_refunds", "seeded_ticket_count"),
                               ("Tickets", "Pending approvals", "Simulated refunds", "Seeded tickets")):
        col.metric(label, data.get(key, 0))
    distribution = data["tickets"]["ticket_status"].value_counts() if data["total_tickets"] else {}
    if len(distribution):
        frame = pd.DataFrame([{"Status": k, "Tickets": v} for k, v in distribution.items()])
        st.plotly_chart(px.bar(frame, x="Status", y="Tickets", title="Tickets by status"))
    else:
        st.info("No ticket records are available to chart yet.")
    st.metric("Resolution rate", f"{data['resolution_rate']:.1f}%")
    st.subheader("Complaint distribution")
    st.dataframe(data["complaint_distribution"], width="stretch", hide_index=True)
    st.subheader("Priority distribution")
    st.dataframe(data["priority_distribution"], width="stretch", hide_index=True)
