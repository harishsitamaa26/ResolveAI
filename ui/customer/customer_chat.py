"""Persistent, customer-scoped conversation."""
import re
import uuid
from pathlib import Path

import streamlit as st

from memory.thread_lock import ConversationBusy

from ui.shared import session_state
from ui.shared.components import bubble


def _open_guest_order(portal, order, messages, summary):
    try:
        token = portal.switch_guest_to_order(order)
    except ValueError:
        st.error("We couldn’t find that order. Check the number and try again.")
        return
    # Only continue the current request that paused for an order number.
    st.session_state.clear()
    st.session_state.portal_token = token
    if (summary and summary["case_status"] == "awaiting_customer"
            and summary["complaint_type"] in {"refund_request", "damaged_product", "order_status"}):
        complaint = next((m["content"] for m in reversed(messages) if m["role"] == "customer"), None)
        if complaint:
            st.session_state.order_handoff = (order, complaint, uuid.uuid4().hex)
    st.rerun()


def _invoke(portal, session, complaint, turn_id):
    pending = st.session_state.setdefault("pending_by_session", {})
    pending[session] = (complaint, turn_id)
    try:
        with st.spinner("Checking your request…"):
            status, _ = portal.send(session, complaint, turn_id)
    except ConversationBusy as exc:
        st.warning(str(exc))
        return
    except PermissionError:
        raise
    except Exception:
        st.error("Submission interrupted. Retry this same message.")
        return
    pending.pop(session, None)
    if status == "failed":
        session_state.set_notice("This request could not be completed. Please try again.", "error")
    st.rerun()


def quick_actions(portal, order, key, disabled):
    tickets = portal.tickets()
    ticket = tickets[0]["ticket_id"] if tickets else None
    actions = [
        ("Track my order", "tracking", f"Where is my order {order}?"),
        ("Request a refund", "wallet", f"Please request a refund for order {order}."),
        ("Report damaged item", "damage", f"My order {order} arrived damaged. What are my options?"),
        ("Check ticket status", "ticket",
         f"What is the status of ticket {ticket}?" if ticket else None),
    ]
    with st.container(key="shortcuts"):
        for index, (label, icon, draft) in enumerate(actions):
            if index % 2 == 0:
                columns = st.columns(2)
            if columns[index % 2].button(label, key=f"action_{icon}", width="stretch",
                                         disabled=disabled):
                if draft:
                    st.session_state[key] = draft
                else:
                    st.caption("This order has no tickets yet.")


def history(portal):
    identity = portal.identity()
    customer = identity.order_id or "guest"
    sessions = portal.conversations()
    labels = {s.session_id: f"{s.updated_at[:10]} · {s.session_id[4:11]}" for s in sessions}
    saved = st.session_state.get("resolveai_conversation")
    key = "thread_" + customer
    if st.session_state.pop("focus_thread", False) or key not in st.session_state or st.session_state[key] not in [None, *labels]:
        st.session_state[key] = saved if saved in labels else None
    with st.container():
        session = st.selectbox("Conversation", [None, *labels], key=key, placeholder="New conversation",
                                   format_func=lambda s: labels.get(s, "New conversation"),
                                   label_visibility="visible")
        if st.button("New conversation", key="new_chat_conversation", width="stretch"):
            session = None
            st.session_state.resolveai_conversation = None
            st.session_state.pop(key, None)
            st.session_state.resolveai_page = "Chat"
            st.rerun()
        st.session_state.resolveai_conversation = session


def render(portal):
    st.html(Path(__file__).with_name("chat.css"))
    identity = portal.identity()
    session = st.session_state.get("resolveai_conversation")
    handoff = st.session_state.get("order_handoff")
    if handoff and identity.order_id == handoff[0] and not session:
        session = portal.new()
        st.session_state.resolveai_conversation = session
        st.session_state.focus_thread = True
        _, complaint, turn_id = st.session_state.pop("order_handoff")
        _invoke(portal, session, complaint, turn_id)
        return
    summary = portal.status(session) if session else None
    pending = st.session_state.get("pending_by_session", {}).get(session)
    locked = bool(summary and (summary["incomplete_workflow"] or summary["approval_status"] == "pending"))
    if pending and st.button("Retry exact submission"):
        _invoke(portal, session, *pending)
    input_key = f"complaint_{identity.order_id or 'guest'}_{session}"
    with st.container(key="conversation"):
        st.html('<div class="ra-title">How can we help you today?</div>')
        if not identity.guest:
            quick_actions(portal, identity.order_id, input_key, locked or bool(pending))
        messages = portal.messages(session) if session else []
        bubble("greeting", "Hello! Welcome to customer support. How can I assist you today?")
        state = summary["case_status"] if summary else None
        if state == "awaiting_approval":
            ticket = f"Ticket {summary['ticket_ids'][0]}. " if summary["ticket_ids"] else ""
            messages.append({"role": "assistant", "content":
                             f"{ticket}Your refund request for {identity.order_id} is pending supervisor review. "
                             "You can check its progress in My Orders."})
        status = {"awaiting_approval": "Under review", "escalated": "With support",
                  "resolved": "Resolved"}.get(state)
        if summary and summary.get("ticket_status"):
            status = summary["ticket_status"].replace("_", " ").title()
        for i, item in enumerate(messages):
            last_reply = i == len(messages) - 1 and item["role"] != "customer"
            bubble(item["role"], item["content"], status if last_reply else None)
        if locked and state not in {"awaiting_approval", "escalated"}:
            st.caption("This conversation is paused for review.")
        prompt = st.chat_input("Ask a support question…" if identity.guest else "Type your message...", key=input_key, disabled=locked or bool(pending),
                               max_chars=4000)
        if prompt and prompt.strip() and not locked and not pending:
            if identity.guest and re.fullmatch(r"ORD[0-9]+", prompt.strip(), re.I):
                _open_guest_order(portal, prompt.strip().upper(), messages, summary)
                return
            if not session:
                session = portal.new()
                st.session_state.focus_thread = True
                st.session_state.resolveai_conversation = session
            _invoke(portal, session, prompt.strip(), uuid.uuid4().hex)

        if identity.order_id:
            with st.container(key="chat_footer", horizontal=True, vertical_alignment="center"):
                st.caption(f"Order {identity.order_id} · Refunds are simulated.")
                if summary:
                    st.button("Refresh status", type="tertiary", key="refresh_chat")
