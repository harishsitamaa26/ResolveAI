"""Supervisor decisions and recovery."""
from html import escape

import streamlit as st

from ui.shared.components import money
from ui.shared.session_state import set_notice


def request_card(portal, item):
    request = item.approval_id
    details = portal.approval_details(request)
    if not details:
        st.caption("The queue changed. Refresh to see the current requests.")
        return
    amount = money(item.requested_amount_cents, item.currency).replace("USD ", "$")
    fields = [
        ("Customer", details["name"]), ("Order ID", item.order_id),
        ("Product", details["product_name"]), ("Reason", item.reason),
        ("Eligibility", "Verified at submission" if item.evidence.get("eligibility") is True else "Unverified"),
    ]
    rows = "".join(f"<dt>{label}</dt><dd>{escape(value)}</dd>" for label, value in fields)
    st.html(f'<section class="ra-request"><div class="ra-title">Pending refund request</div>'
            f'<strong>{escape(amount)}</strong><dl>{rows}</dl></section>')
    left, right = st.columns(2)
    if left.button("Approve", key="approve_" + request, type="primary", icon=":material/check:", width="stretch"):
        st.session_state.review = (request, "approved")
    if right.button("Reject", key="reject_" + request, icon=":material/close:", width="stretch"):
        st.session_state.review = (request, "rejected")
    selected, decision = st.session_state.get("review", (None, None))
    if selected != request:
        return
    label = "approval" if decision == "approved" else "rejection"
    st.caption(f"{request} · {item.customer_id} · {item.ticket_id}")
    with st.expander("Verified evidence", expanded=True):
        st.json(item.evidence, expanded=False)
    with st.form(f"decision_{request}_{decision}", enter_to_submit=False):
        reason = st.text_input("Decision reason", max_chars=500, key=f"reason_{request}_{decision}")
        confirm = st.checkbox(f"I reviewed the evidence and confirm this {label}",
                              key=f"confirm_{request}_{decision}")
        submit = st.form_submit_button(f"Confirm {label}", type="primary", key="submit_" + request)
        cancel = st.form_submit_button("Cancel")
    if cancel:
        st.session_state.pop("review", None)
        st.rerun()
    if submit:
        if not reason.strip() or not confirm:
            st.error("Enter a reason and confirm your review.")
            return
        try:
            set_notice(portal.decide(request, decision, reason))
        except (ValueError, KeyError):
            set_notice("Decision or execution could not be confirmed. Check the updated queue.", "error")
        st.session_state.pop("review", None)
        st.rerun()


def render(portal):
    pending, recovery = portal.queue()
    if not pending:
        st.info("No eligible refund requests are waiting for a decision.")
    for item in pending:
        with st.container(key="refund_" + item.approval_id):
            request_card(portal, item)
    st.button("Refresh queue")
    if recovery:
        st.subheader("Decided requests awaiting recovery")
        for item in recovery:
            if st.button(f"Resume {item.approval_id} · {item.approval_status}"):
                set_notice(portal.resume(item.approval_id))
                st.rerun()
    st.subheader("Escalated tickets for human review")
    tickets = [t for t in portal.tickets() if t["ticket_status"] == "escalated"]
    if tickets:
        st.dataframe(tickets, hide_index=True, width="stretch")
    else:
        st.caption("No escalations.")
