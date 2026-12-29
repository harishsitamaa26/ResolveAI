import sqlite3
import os
import subprocess
import sys

import pytest

from config.settings import Settings
from memory.session_manager import SessionManager
from services.authorization_service import AuthorizationService


def test_supervisor_identity_must_be_in_configured_registry():
    auth = AuthorizationService(Settings("x", "https://example.test", "mock", None,
                                         supervisor_ids=("SUP-DEMO-1",)))
    assert auth.authenticate_supervisor_cli("SUP-DEMO-1").supervisor_id == "SUP-DEMO-1"
    with pytest.raises(PermissionError):
        auth.authenticate_supervisor_cli("CUST0001")


def test_existing_session_table_is_migrated_without_losing_ownership(tmp_path):
    path = tmp_path / "old-checkpoints.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE memory_sessions (session_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL UNIQUE, customer_id TEXT NOT NULL, case_id TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('active', 'awaiting_customer', 'resolved', 'escalated', 'failed', 'closed')), created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
    db.execute("CREATE INDEX idx_memory_sessions_customer_updated ON memory_sessions(customer_id, updated_at)")
    db.execute("INSERT INTO memory_sessions VALUES ('ses_old', 'thr_old', 'CUST0001', 'case_old', 'active', 'now', 'now')")
    db.commit()
    db.close()
    manager = SessionManager(str(path))
    try:
        record = manager.get_session("ses_old", "CUST0001")
        assert record.customer_id == "CUST0001"
        manager.update_status("ses_old", "CUST0001", "awaiting_approval")
        assert manager.get_session("ses_old", "CUST0001").status == "awaiting_approval"
    finally:
        manager.close()


def test_supervisor_cli_records_decision_and_resumes_without_live_model_call(tmp_path):
    from tests.test_human_interrupt import RefundServiceMock
    from memory.application import PersistentMemoryApplication
    from database.seed_data import seed_database
    from services.approval_service import ApprovalService
    from services.authorization_service import AuthorizationService

    database = tmp_path / "cli-business.db"
    checkpoint = tmp_path / "cli-checkpoints.db"
    seed_database(database)
    config = Settings("mock", "https://example.test", "mock", None, database_path=str(database),
                      checkpoint_path=str(checkpoint), supervisor_ids=("SUP-DEMO-001",))
    authorization = AuthorizationService(config)
    app = PersistentMemoryApplication(llm_service=RefundServiceMock(), configuration=config,
                                      authorization_service=authorization)
    session = app.create_conversation("CUST0008")
    pending = app.invoke(session.session_id, "CUST0008", "Please refund order ORD1008")
    app.close()

    import secrets
    code = secrets.token_urlsafe()
    command_env = dict(os.environ, SUPERVISOR_UI_PASSCODE=code, SUPERVISOR_UI_ID="SUP-DEMO-001")
    command_env.update({"DATABASE_PATH": str(database), "CHECKPOINT_PATH": str(checkpoint),
                        "SUPERVISOR_IDS": "SUP-DEMO-001", "MEMORY_ENABLED": "true"})
    result = subprocess.run([sys.executable, "scripts/supervisor_approval.py", "--supervisor-id", "SUP-DEMO-001",
                             "approve", pending.approval_id, "--reason", "Verified by supervisor"],
                            cwd=str(__import__("pathlib").Path(__file__).resolve().parents[1]),
                            env=command_env, input=code + "\n", capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "simulated" in result.stdout
    service = ApprovalService(database, authorization=authorization)
    db = sqlite3.connect(database)
    try:
        assert db.execute("SELECT approval_status FROM refund_approvals WHERE approval_id = ?", (pending.approval_id,)).fetchone()[0] == "approved"
        assert db.execute("SELECT COUNT(*) FROM refunds WHERE idempotency_key = (SELECT idempotency_key FROM refund_approvals WHERE approval_id = ?)", (pending.approval_id,)).fetchone()[0] == 1
    finally:
        db.close()
