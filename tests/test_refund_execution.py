import pytest

from database.connection import connect
from services.approval_service import ApprovalDecision, ApprovalService
from services.refund_service import RefundExecutionService

from tests.test_approval_service import setup_service


def test_approved_refund_executes_simulated_once(tmp_path):
    path, approvals, _, supervisor, request = setup_service(tmp_path)
    approvals.decide(request.approval_id, ApprovalDecision(decision="approved", reason="Verified order."), supervisor)
    service = RefundExecutionService(path)
    kwargs = dict(approval_id=request.approval_id, session_id=request.session_id, thread_id=request.thread_id,
                  customer_id=request.customer_id, case_id=request.case_id,
                  order_id=request.order_id, amount_cents=request.requested_amount_cents, currency=request.currency)
    first = service.execute_approved(**kwargs)
    second = service.execute_approved(**kwargs)
    assert first["status"] == second["status"] == "simulated"
    assert second["already_executed"] is True
    assert first["refund"]["refund_id"] == second["refund"]["refund_id"]
    db = connect(path)
    try:
        assert db.execute("SELECT COUNT(*) FROM refunds WHERE idempotency_key = ?", (request.idempotency_key,)).fetchone()[0] == 1
        assert db.execute("SELECT payment_status FROM orders WHERE order_id = ?", (request.order_id,)).fetchone()[0] == "refunded"
        assert db.execute("SELECT COUNT(*) FROM audit_logs WHERE action = 'simulated_refund_executed'").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM audit_logs WHERE action = 'refund_duplicate_execution_prevented'").fetchone()[0] == 1
    finally:
        db.close()


def test_customer_cannot_execute_without_persisted_approval(tmp_path):
    path, _, _, _, request = setup_service(tmp_path)
    with pytest.raises(PermissionError, match="approval"):
        RefundExecutionService(path).execute_approved(
            approval_id=request.approval_id, session_id=request.session_id, thread_id=request.thread_id,
            customer_id=request.customer_id, case_id=request.case_id,
            order_id=request.order_id, amount_cents=request.requested_amount_cents, currency=request.currency)


def test_action_amount_must_match_exact_approved_request(tmp_path):
    path, approvals, _, supervisor, request = setup_service(tmp_path)
    approvals.decide(request.approval_id, ApprovalDecision(decision="approved", reason="Approved."), supervisor)
    with pytest.raises(PermissionError, match="exact persisted request"):
        RefundExecutionService(path).execute_approved(
            approval_id=request.approval_id, session_id=request.session_id, thread_id=request.thread_id,
            customer_id=request.customer_id, case_id=request.case_id,
            order_id=request.order_id, amount_cents=request.requested_amount_cents - 1, currency=request.currency)


def test_customer_and_thread_must_match_persisted_approval(tmp_path):
    path, approvals, _, supervisor, request = setup_service(tmp_path)
    approvals.decide(request.approval_id, ApprovalDecision(decision="approved", reason="Approved."), supervisor)
    service = RefundExecutionService(path)
    base = dict(approval_id=request.approval_id, session_id=request.session_id, thread_id=request.thread_id,
                customer_id=request.customer_id, case_id=request.case_id, order_id=request.order_id,
                amount_cents=request.requested_amount_cents, currency=request.currency)
    with pytest.raises(PermissionError, match="trusted customer case"):
        service.execute_approved(**{**base, "customer_id": "CUST0001"})
    with pytest.raises(PermissionError, match="workflow thread"):
        service.execute_approved(**{**base, "thread_id": "different-thread"})


@pytest.mark.parametrize("change", [
    "UPDATE orders SET delivered_at = '2000-01-01' WHERE order_id = ?",
    "UPDATE shipments SET actual_delivery = NULL WHERE order_id = ?",
])
def test_policy_change_after_approval_blocks_execution(tmp_path, change):
    path, approvals, _, supervisor, request = setup_service(tmp_path)
    approvals.decide(request.approval_id, ApprovalDecision(decision="approved", reason="Approved."), supervisor)
    db = connect(path)
    try:
        with db:
            db.execute(change, (request.order_id,))
    finally:
        db.close()
    result = RefundExecutionService(path).execute_approved(
        approval_id=request.approval_id, session_id=request.session_id, thread_id=request.thread_id,
        customer_id=request.customer_id, case_id=request.case_id,
        order_id=request.order_id, amount_cents=request.requested_amount_cents, currency=request.currency)
    assert result["status"] == "blocked"
    db = connect(path)
    try:
        assert db.execute("SELECT COUNT(*) FROM refunds WHERE idempotency_key = ?", (request.idempotency_key,)).fetchone()[0] == 0
        assert db.execute("SELECT execution_status FROM refund_approvals WHERE approval_id = ?", (request.approval_id,)).fetchone()[0] == "blocked"
    finally:
        db.close()


def test_transaction_rolls_back_refund_order_ticket_and_approval_together(tmp_path):
    path, approvals, _, supervisor, request = setup_service(tmp_path)
    approvals.decide(request.approval_id, ApprovalDecision(decision="approved", reason="Approved."), supervisor)
    db = connect(path)
    try:
        db.execute("CREATE TRIGGER fail_refund_audit BEFORE INSERT ON audit_logs WHEN NEW.action = 'simulated_refund_executed' BEGIN SELECT RAISE(ABORT, 'forced'); END")
        db.commit()
    finally:
        db.close()
    with pytest.raises(Exception):
        RefundExecutionService(path).execute_approved(
            approval_id=request.approval_id, session_id=request.session_id, thread_id=request.thread_id,
            customer_id=request.customer_id, case_id=request.case_id,
            order_id=request.order_id, amount_cents=request.requested_amount_cents, currency=request.currency)
    db = connect(path)
    try:
        assert db.execute("SELECT COUNT(*) FROM refunds WHERE idempotency_key = ?", (request.idempotency_key,)).fetchone()[0] == 0
        assert db.execute("SELECT payment_status FROM orders WHERE order_id = ?", (request.order_id,)).fetchone()[0] == "paid"
        assert db.execute("SELECT execution_status FROM refund_approvals WHERE approval_id = ?", (request.approval_id,)).fetchone()[0] == "not_started"
    finally:
        db.close()
