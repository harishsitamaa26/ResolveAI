"""ResolveAI authenticated Streamlit entry point."""
import os
import streamlit as st

from memory.thread_lock import ConversationBusy

from services.portal import Portal
from ui.shared import components, session_state
from ui.shared.runtime import LIVE_MODE, database_paths, get_backend


def _end_session(auth, token):
    try:
        auth.logout(token)
    except PermissionError:
        pass  # Already expired.
    st.session_state.clear()


def _workspace(role, title, render):
    st.set_page_config(page_title=f"ResolveAI · {title}", layout="wide", initial_sidebar_state="collapsed")
    testing = os.getenv("RESOLVEAI_TEST_MOCK_LLM") == "1"
    database, checkpoints = database_paths(LIVE_MODE)
    app = get_backend(LIVE_MODE, str(database), str(checkpoints), role=role, use_mock_llm=testing)
    menu = components.header(role == "Supervisor")
    token = st.session_state.get("portal_token")
    if role == "Supervisor":
        if not token:
            try:
                token = app.authorization.begin_local_admin()
            except PermissionError:
                st.error("Admin access is disabled. Enable RESOLVEAI_LOCAL_DEMO_ADMIN=1 on 127.0.0.1 with an allowlisted supervisor.")
                return
            st.session_state.portal_token = token
        app.authorization.verify(token, role)
        from ui.admin import settings_page
        with menu:
            settings_page.render(Portal(app, token))
    else:
        if not token:
            from ui.customer.welcome import welcome
            menu.caption("Enter a fictional order number or continue as a guest.")
            welcome(app)
            return
        identity = app.authorization.verify(token, role)
        from ui.customer.customer_chat import history
        with menu:
            st.markdown("**Guest support**" if identity.guest else f"**Order · {identity.order_id}**")
            history(Portal(app, token))
            st.button("End session", key="logout", width="stretch",
                      on_click=_end_session, args=(app.authorization, token))
        if identity.guest:
            st.caption("For order help, send your order number by itself in chat to open a separate order session.")
            st.button("Enter order number", on_click=_end_session, args=(app.authorization, token))
    portal = Portal(app, token)
    session_state.show_notice()
    render(portal)
    if role == "Supervisor":
        st.caption("Local demo · Anyone with access can act as supervisor. Refunds are simulated.")


def run(role, title, render):
    try:
        _workspace(role, title, render)
    except PermissionError:
        st.session_state.clear()
        st.rerun()
    except ConversationBusy as exc:
        st.warning(str(exc))
        st.button("Refresh workspace")
    except Exception:
        st.error("Unable to load this workspace. Refresh to check the saved state.")
