"""Scoped ticket lists and supervisor updates."""
import streamlit as st

from ui.shared.session_state import set_notice


def render(portal):
    supervisor = portal.identity().role == "Supervisor"
    st.subheader("Support tickets" if supervisor else "My Tickets")
    rows = portal.tickets()
    if not rows:
        st.info("No tickets yet.")
        return
    for col, field, label in zip(st.columns(3), ("ticket_status", "complaint_type", "priority"),
                                 ("Status", "Complaint type", "Priority")):
        selection = col.selectbox(label, ["All"] + sorted({row[field] for row in rows}))
        if selection != "All":
            rows = [row for row in rows if row[field] == selection]
    columns = {"ticket_id": "Ticket", "customer_id": "Customer", "order_id": "Order",
               "complaint_type": "Issue", "ticket_status": "Status", "priority": "Priority",
               "resolution": "Resolution", "created_at": "Created", "updated_at": "Updated"}
    st.dataframe(rows, width="stretch", hide_index=True, column_config=columns)
    editable = [r["ticket_id"] for r in rows if r["ticket_status"] in {"open", "in_progress", "escalated"}]
    if supervisor and editable:
        with st.expander("Update support ticket"):
            st.caption("Refund decisions are managed in Approvals. The note is visible to the customer.")
            ticket = st.selectbox("Ticket", editable)
            with st.form("update_" + ticket, clear_on_submit=True):
                status = st.radio("New status", ["in_progress", "resolved"], horizontal=True)
                note = st.text_input("Support note", max_chars=1000)
                if st.form_submit_button("Save update"):
                    try:
                        portal.manage_ticket(ticket, status, note)
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        set_notice("Ticket updated.")
                        st.rerun()
