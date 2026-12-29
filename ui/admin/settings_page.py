"""Read-only operations settings."""
import streamlit as st


def render(portal):
    settings = portal.settings()
    st.subheader("System settings")
    with st.container(border=True):
        for label, value in settings.items():
            left, right = st.columns(2)
            left.caption(label)
            right.text(value)
    st.caption("Settings are managed in the local environment. Refunds are simulated.")
