"""Mode-aware backend construction. Cached resources never contain a customer identity."""
from dataclasses import replace
import os
from pathlib import Path

import streamlit as st

from agents.demo_models import MockSupportLLM
from config.settings import PROJECT_ROOT, settings
from database.connection import connect
from memory.application import PersistentMemoryApplication
from services import llm_service
from services.portal import PortalAuthorization
from streamlit.runtime.scriptrunner import get_script_run_ctx


def connection_id():
    return get_script_run_ctx().session_id


MOCK_MODE = "Mock Demo Mode"
LIVE_MODE = "Live AI Mode"


def _absolute(value):
    return (PROJECT_ROOT / Path(value).expanduser()).resolve()


def database_paths(mode: str):
    if mode == MOCK_MODE:
        database = os.getenv("RESOLVEAI_MOCK_DATABASE_PATH", "database/resolveai_mock.db")
        checkpoint = os.getenv("RESOLVEAI_MOCK_CHECKPOINT_PATH", "memory/resolveai_mock_checkpoints.db")
    elif os.getenv("RESOLVEAI_TEST_MOCK_LLM") == "1":
        database = os.environ["RESOLVEAI_TEST_DATABASE_PATH"]
        checkpoint = os.environ["RESOLVEAI_TEST_CHECKPOINT_PATH"]
    else:
        database, checkpoint = settings.database_path, settings.checkpoint_path
    return _absolute(database), _absolute(checkpoint)


@st.cache_resource(show_spinner=False)
def get_backend(mode: str, database_path: str, checkpoint_path: str, *, role: str, use_mock_llm: bool = False):
    """One process-wide backend with per-call trusted customer context."""
    paths = _absolute(database_path), _absolute(checkpoint_path)
    if paths[0] == paths[1]:
        raise ValueError("Business and checkpoint storage must be distinct.")
    if mode == MOCK_MODE or use_mock_llm:
        if set(paths).intersection({_absolute(settings.database_path), _absolute(settings.checkpoint_path)}):
            raise ValueError("Test models require isolated database paths.")
    configuration = replace(settings, database_path=str(paths[0]), checkpoint_path=str(paths[1]))
    authorization = PortalAuthorization
    if role == "Supervisor":
        from ui.admin.access import LocalAdminAuthorization
        authorization = LocalAdminAuthorization
    return PersistentMemoryApplication(
        llm_service=MockSupportLLM() if mode == MOCK_MODE or use_mock_llm else llm_service,
        configuration=configuration,
        authorization_service=authorization(configuration, connection_id, role),
        enable_mock_fault_simulation=(mode == MOCK_MODE),
    )


def backend_health(app: PersistentMemoryApplication) -> dict:
    try:
        db = connect(app.configuration.database_path)
        table_count = db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        customer_count = db.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
        database_ok = table_count > 0
    except Exception:
        database_ok, customer_count = False, 0
    finally:
        if 'db' in locals():
            db.close()
    return {"database_available": database_ok,
            "checkpoint_available": app.checkpoints.connection_open,
            "customer_count": customer_count}
