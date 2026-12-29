import pytest

from database.connection import connect
from memory.application import PersistentMemoryApplication
from services.approval_service import ApprovalDecision
from tests.test_human_interrupt import RefundServiceMock, make_app


def test_recovery_after_refund_commit_before_graph_checkpoint_does_not_duplicate(tmp_path, monkeypatch):
    app, config, authorization, supervisor = make_app(tmp_path)
    session = app.create_conversation("CUST0008")
    pending = app.invoke(session.session_id, "CUST0008", "Please refund order ORD1008")
    app.approvals.decide(pending.approval_id,
                         ApprovalDecision(decision="approved", reason="Verified policy."), supervisor)

    from services.refund_service import RefundExecutionService
    original_execute = RefundExecutionService.execute_approved
    committed = {"value": False}

    def execute_then_mark(self, **kwargs):
        result = original_execute(self, **kwargs)
        committed["value"] = True
        return result

    monkeypatch.setattr(RefundExecutionService, "execute_approved", execute_then_mark)
    saver = app.checkpoints.saver
    original_put = saver.put
    raised = {"value": False}

    def fail_checkpoint_after_action(*args, **kwargs):
        if committed["value"] and not raised["value"]:
            raised["value"] = True
            raise RuntimeError("simulated checkpoint interruption after business commit")
        return original_put(*args, **kwargs)

    monkeypatch.setattr(saver, "put", fail_checkpoint_after_action)
    with pytest.raises(RuntimeError, match="checkpoint interruption"):
        app.resume_approval(pending.approval_id, supervisor)
    assert committed["value"] is True
    app.close()

    recovered = PersistentMemoryApplication(llm_service=RefundServiceMock(), configuration=config,
                                            authorization_service=authorization)
    try:
        result = recovered.resume_approval(pending.approval_id, supervisor)
        db = connect(config.database_path)
        try:
            count = db.execute("""SELECT COUNT(*) FROM refunds WHERE idempotency_key = (
                SELECT idempotency_key FROM refund_approvals WHERE approval_id = ?)""",
                               (pending.approval_id,)).fetchone()[0]
        finally:
            db.close()
        assert result.case_status == "resolved"
        assert count == 1
    finally:
        recovered.close()
