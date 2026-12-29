import streamlit as st

from ui.shared import components, support_tickets
from ui.customer import customer_chat


def render(portal):
    if portal.identity().guest:
        customer_chat.render(portal)
        return
    page = components.navigation(["Chat", "My Orders", "My Tickets"])
    if page == "Chat":
        customer_chat.render(portal)
    elif page == "My Tickets":
        support_tickets.render(portal)
    else:
        st.subheader(page)
        st.dataframe(portal.orders(), hide_index=True, width="stretch")
        st.subheader("Refund status")
        st.button("Refresh status")
        st.caption("All refunds are simulated. No real payments are processed.")
        rows = portal.refunds()
        for row in rows:
            row["amount"] = components.money(row.pop("cents"), row.pop("currency"))
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch")
        else:
            st.info("No refund requests for this order.")
