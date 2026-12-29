"""Home and live system health view."""
import streamlit as st

from tools.schemas import ToolContext
from tools.tool_registry import get_approved_tools
from ui.shared.components import status_label
from ui.shared.runtime import LIVE_MODE, MOCK_MODE, backend_health


def render(app, mode: str, customer_id: str):
    config = app.configuration
    health = backend_health(app)
    st.title("ResolveAI Support Operations")
    st.caption("Intelligent support for a fictional e-commerce business. Local demonstration only; no real payments are processed.")
    mode_color = "green" if mode == MOCK_MODE else "orange"
    st.markdown(f"**Execution mode:** :{mode_color}[{mode}]  ·  **Customer:** `{customer_id}`")

    columns = st.columns(4)
    columns[0].metric("Business database", "Available" if health["database_available"] else "Unavailable")
    columns[1].metric("SQLite checkpoint", "Available" if health["checkpoint_available"] else "Unavailable")
    columns[2].metric("Fictional customers", health["customer_count"])
    columns[3].metric("Human approval", "Enabled")

    st.subheader("What the agent can do")
    left, right = st.columns(2)
    with left:
        st.markdown("- Investigate customer-owned orders and shipments\n- Check refund and replacement policy\n- Create and update support tickets\n- Carry conversation state across restarts")
    with right:
        st.markdown("- Choose tools dynamically and use their results\n- Retry classified temporary failures\n- Pause eligible refund requests for supervisor review\n- Record approved refunds as simulated SQLite entries")

    context = ToolContext(customer_id=customer_id, session_id="health-check", case_id="health-check",
                          database_path=config.database_path)
    tools = get_approved_tools(context)
    with st.expander(f"Registered business tools ({len(tools)})"):
        st.write(", ".join(sorted(tool.name for tool in tools)))

    st.subheader("Model configuration")
    if mode == MOCK_MODE:
        st.info("Mock Demo Mode runs the real LangGraph and SQLite tools with deterministic model responses. It does not call OpenRouter.")
        st.write("Model behavior: **MockSupportLLM** (no network)")
    else:
        st.warning("Live AI Mode uses OpenRouter only after you submit a customer message. Calls can consume paid credits.")
        st.write(f"Primary model: `{config.primary_model}`")
        st.write(f"Fallback model: `{config.fallback_model or 'disabled'}`")
        st.write(f"OpenRouter key: {'configured' if config.openrouter_api_key else 'missing'} (value hidden)")

    st.subheader("Architecture")
    st.code("Streamlit UI → PersistentMemoryApplication → LangGraph ReAct workflow\n                         ↘ SQLite business tools / refund approval service\n              SQLite checkpointer ↗", language="text")
