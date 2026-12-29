
from base64 import b64encode
from html import escape
from pathlib import Path

import streamlit as st


LOGO = """<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50" viewBox="0 0 50 50" aria-hidden="true">
<rect width="50" height="50" rx="12" fill="#164E63"/>
<g fill="none" stroke="white" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.4">
<path d="M13 27v-3a12 12 0 0 1 24 0v8q0 6-8 6h-3"/>
<rect x="13" y="24" width="6" height="10" rx="2"/>
<rect x="31" y="24" width="6" height="10" rx="2"/></g></svg>"""


def header(admin=False):
    st.html(Path(__file__).with_name("styles.css"))
    with st.container(key="masthead"):
        brand, menu = st.columns([10, 1], vertical_alignment="center")
        subtitle = "Support Operations Center" if admin else "Customer Support Assistant"
        brand.html(f"""<div class="ra-head"><img alt="" width="44" height="44"
            src="data:image/svg+xml;base64,{b64encode(LOGO.encode()).decode()}">
            <div><strong>ResolveAI</strong><div>{subtitle}</div></div></div>""")
        with menu:
            return st.popover("Settings" if admin else "Session",
                              icon=":material/verified_user:" if admin else ":material/account_circle:")


def cards(data):
    with st.container(key="kpis"):
        for col, (label, key) in zip(st.columns(4), [
            ("Total cases", "total_tickets"), ("Resolved", "resolved_tickets"),
            ("Pending", "pending_approvals"), ("Escalated", "escalated_tickets")]):
            col.metric(label, data[key], border=False)


def navigation(pages):
    return st.radio("Workspace", pages,
                    width="stretch", horizontal=True, key="resolveai_page", label_visibility="collapsed")


def bubble(role, content, request_status=None):
    label = "You" if role == "customer" else "ResolveAI"
    style = "greeting" if role == "greeting" else label
    footer = ""
    if request_status:
        tone = "review" if request_status == "Under review" else "neutral"
        footer = (f'<footer>Request status<span class="{tone}">'
                  f'{escape(request_status)}</span></footer>')
    st.html(f'<div class="ra-msg {style}"><small>{label}</small>{escape(content)}{footer}</div>')


def status_label(value):
    return str(value or "unknown").replace("_", " ").title()


def status(value):
    tone = {"resolved": "ok", "failed": "bad", "awaiting_approval": "wait",
            "escalated": "wait", "pending": "wait"}.get(value, "idle")
    return f'<b class="{tone}">{escape(status_label(value))}</b>'


def event(label, tone="ok"):
    icon = {"ok": "✓", "bad": "!", "wait": "…", "retry": "↻", "switch": "⇄"}[tone]
    return f'<div class="ra-event"><i class="{tone}">{icon}</i>{escape(label)}</div>'


def empty_state(title, message):
    st.info(f"**{title}**\n\n{message}")


def safe_error(message, *, diagnostic=None):
    st.error(message)
    if diagnostic:
        st.caption(diagnostic)


def money(cents, currency="USD"):
    return f"{currency} {cents / 100:,.2f}"


