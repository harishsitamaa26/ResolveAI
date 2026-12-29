"""Small helpers for Streamlit rerun-safe state."""
import streamlit as st


def set_notice(message: str, kind: str = "success"):
    st.session_state["resolveai_notice"] = {"message": message, "kind": kind}


def show_notice():
    notice = st.session_state.get("resolveai_notice")
    if not notice:
        return
    render = getattr(st, notice.get("kind", "success"), st.info)
    render(notice["message"])
    st.session_state["resolveai_notice"] = None
