"""Order and public self-service access for fictional records."""
import streamlit as st

from services.portal import Portal


def welcome(app):
    with st.container(key="welcome"):
        st.html("""<div class="ra-welcome"><small>Customer support</small>
            <h1>How can we help?</h1>
            <p>Get help with a specific order or ask a general question.</p></div>""")
        order, guest = st.columns(2, gap="medium")
        with order, st.form("order_access"):
            st.subheader("Continue with order number")
            st.caption("Track a delivery, check a ticket or request a refund.")
            value = st.text_input("Order number", placeholder="e.g. ORD1001", max_chars=24)
            if st.form_submit_button("Continue", type="primary", width="stretch"):
                try:
                    token = app.authorization.begin_order(value)
                except ValueError:
                    st.error("We couldn’t find that order. Check the number and try again.")
                else:
                    st.session_state.clear()
                    st.session_state.portal_token = token
                    st.rerun()
        with guest, st.container(border=True):
            st.subheader("Ask a general question")
            st.caption("Explore our delivery, cancellation, refund and replacement policies.")
            st.write("Guest chat has no access to orders or tickets. You can enter an order number later.")
            if st.button("Continue as guest", width="stretch"):
                token = app.authorization.begin_guest()
                session = Portal(app, token).new()
                st.session_state.clear()
                st.session_state.portal_token = token
                st.session_state.resolveai_conversation = session
                st.rerun()
        st.caption("Local demo · Use fictional orders only. Anyone with an order number can view its history.")
