import pytest
from concurrent.futures import ThreadPoolExecutor

from config.settings import Settings
from database.connection import connect
from database.seed_data import seed_database
from services.approval_service import ApprovalDecision, ApprovalService
from services.authorization_service import AuthorizationService


def setup_service(tmp_path):
    path = tmp_path / "approval.db"
    seed_database(path)
    settings = Settings("test", "https://example.test", "mock", None, database_path=str(path),
                        supervisor_ids=("SUP-DEMO-001",))
    auth = AuthorizationService(settings)
    service = ApprovalService(path, authorization=auth)
    supervisor = auth.authenticate_supervisor_cli("SUP-DEMO-001")
    request = service.create_request(session_id="session-a", thread_id="thread-a", case_id="case-a",
                                     customer_id="CUST0008", order_id="ORD1008", reason="Item arrived late.")
    return path, service, auth, supervisor, request


def test_pending_request_is_durable_and_idempotent(tmp_path):
    path, service, _, supervisor, request = setup_service(tmp_path)
    duplicate = service.create_request(session_id="session-a", thread_id="thread-a", case_id="case-a",
                                       customer_id="CUST0008", order_id="ORD1008", reason="Item arrived late.")
    assert duplicate.approval_id == request.approval_id
    assert service.list_pending(supervisor)[0].ticket_id == request.ticket_id
    db = connect(path)
    try:
        assert db.execute("SELECT COUNT(*) FROM refund_approvals").fetchone()[0] == 1
        assert db.execute("SELECT ticket_status FROM support_tickets WHERE ticket_id = ?", (request.ticket_id,)).fetchone()[0] == "pending_approval"
    finally:
        db.close()


def test_approval_is_bound_to_trusted_thread_and_case(tmp_path):
    _, service, _, supervisor, request = setup_service(tmp_path)
    with pytest.raises(PermissionError):
        service.get_for_workflow(request.approval_id, session_id="session-a", thread_id="other", case_id="case-a")


def test_request_cannot_exceed_refundable_balance(tmp_path):
    _, service, _, _, _ = setup_service(tmp_path)
    with pytest.raises(ValueError, match="refundable balance"):
        service.create_request(session_id="session-b", thread_id="thread-b", case_id="case-b",
                               customer_id="CUST0008", order_id="ORD1008", reason="Refund",
                               requested_amount_cents=999999)


def test_only_configured_supervisor_context_can_decide(tmp_path):
    _, service, _, supervisor, request = setup_service(tmp_path)
    decision = ApprovalDecision(decision="approved", reason="Verified against policy.")
    with pytest.raises(PermissionError):
        service.decide(request.approval_id, decision, {"role": "supervisor", "supervisor_id": "SUP-DEMO-001"})
    with pytest.raises(PermissionError):
        service.decide(request.approval_id, decision, "SUP-DEMO-001")
    forged = type(supervisor)(supervisor_id=supervisor.supervisor_id, issuer=supervisor.issuer)
    with pytest.raises(PermissionError):
        service.decide(request.approval_id, decision, forged)
    db = connect(service.database_path)
    try:
        assert db.execute("SELECT COUNT(*) FROM audit_logs WHERE action = 'approval_authorization_denied'").fetchone()[0] == 3
    finally:
        db.close()


def test_decision_is_atomic_and_duplicate_decision_cannot_overwrite(tmp_path):
    _, service, _, supervisor, request = setup_service(tmp_path)
    approved = service.decide(request.approval_id, ApprovalDecision(decision="approved", reason="Approved after review."), supervisor)
    assert approved.approval_status == "approved"
    with pytest.raises(ValueError, match="pending"):
        service.decide(request.approval_id, ApprovalDecision(decision="rejected", reason="Changed my mind."), supervisor)


def test_expired_approval_cannot_be_decided(tmp_path):
    path, service, _, supervisor, request = setup_service(tmp_path)
    db = connect(path)
    try:
        with db:
            db.execute("UPDATE refund_approvals SET expires_at = '2000-01-01T00:00:00+00:00' WHERE approval_id = ?", (request.approval_id,))
    finally:
        db.close()
    with pytest.raises(ValueError, match="expired"):
        service.decide(request.approval_id, ApprovalDecision(decision="approved", reason="Approved."), supervisor)
    assert service.get(request.approval_id, supervisor).approval_status == "expired"


def test_cancelled_approval_cannot_be_decided(tmp_path):
    path, service, _, supervisor, request = setup_service(tmp_path)
    db = connect(path)
    try:
        with db:
            db.execute("UPDATE refund_approvals SET approval_status = 'cancelled' WHERE approval_id = ?", (request.approval_id,))
    finally:
        db.close()
    with pytest.raises(ValueError, match="pending"):
        service.decide(request.approval_id, ApprovalDecision(decision="approved", reason="Approved."), supervisor)


def test_concurrent_decisions_have_one_winner(tmp_path):
    _, service, _, supervisor, request = setup_service(tmp_path)
    def decide(value):
        try:
            return service.decide(request.approval_id,
                                  ApprovalDecision(decision=value, reason="Reviewed."), supervisor).approval_status
        except ValueError:
            return "lost_race"
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(decide, ("approved", "rejected")))
    assert outcomes.count("lost_race") == 1
    assert sum(item in {"approved", "rejected"} for item in outcomes) == 1


def test_ticket_and_approval_writes_roll_back_when_request_insert_fails(tmp_path):
    path = tmp_path / "rollback.db"
    seed_database(path)
    service = ApprovalService(path)
    db = connect(path)
    try:
        db.execute("CREATE TRIGGER fail_approval BEFORE INSERT ON refund_approvals BEGIN SELECT RAISE(ABORT, 'forced'); END")
        db.commit()
    finally:
        db.close()
    with pytest.raises(Exception):
        service.create_request(session_id="session-x", thread_id="thread-x", case_id="case-x",
                               customer_id="CUST0008", order_id="ORD1008", reason="Refund")
    db = connect(path)
    try:
        assert db.execute("SELECT COUNT(*) FROM support_tickets WHERE idempotency_key = 'case:case-x'").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM refund_approvals WHERE case_id = 'case-x'").fetchone()[0] == 0
    finally:
        db.close()
