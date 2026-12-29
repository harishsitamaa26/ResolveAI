"""Durable refund approval requests and supervisor decisions."""
import json
import hashlib
import sqlite3
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from config.settings import PROJECT_ROOT
from database.init_db import initialize_database
from database.connection import connect
from services.observability import record_decision
from services.authorization_service import AuthorizationService, SupervisorContext


class ApprovalDecision(BaseModel):
    decision: Literal["approved", "rejected"]
    reason: str = Field(min_length=1, max_length=500)


class ApprovalRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")
    approval_id: str
    session_id: str
    thread_id: str
    case_id: str
    customer_id: str
    order_id: str
    ticket_id: str
    action_type: str
    requested_amount_cents: int
    currency: str
    reason: str
    evidence: dict
    approval_status: str
    requested_at: str
    decided_at: Optional[str] = None
    decided_by: Optional[str] = None
    decision_reason: Optional[str] = None
    execution_status: str
    idempotency_key: str
    expires_at: str
    refund_id: Optional[str] = None


def _now():
    return datetime.now(timezone.utc).isoformat()


def _record(row):
    values = dict(row)
    values["evidence"] = json.loads(values.pop("evidence_json"))
    return ApprovalRecord.model_validate(values)


class ApprovalService:
    def __init__(self, database_path=None, *, authorization: Optional[AuthorizationService] = None,
                 approval_ttl_hours: int = 24, initialize_schema: bool = True):
        self.database_path = database_path
        self.authorization = authorization or AuthorizationService()
        self.approval_ttl_hours = approval_ttl_hours
        if initialize_schema:
            initialize_database(database_path)

    def _path(self):
        return self.database_path

    @staticmethod
    def _verified_order(db, customer_id, order_id):
        row = db.execute("SELECT * FROM orders WHERE customer_id = ? AND order_id = ?", (customer_id, order_id)).fetchone()
        if row is None:
            raise PermissionError("Order could not be verified for this customer")
        return dict(row)

    @staticmethod
    def _eligible(order):
        policy_path = PROJECT_ROOT / "data" / "company_policies.json"
        policy_data = json.loads(policy_path.read_text(encoding="utf-8"))
        policy = policy_data["refund_eligibility"]
        if order["payment_status"] not in {"paid", "partially_refunded"}:
            return False, 0, "Order payment is not refundable.", policy_data["policy_version"]
        if order["order_status"] not in {"delivered", "returned"} or not order["delivered_at"]:
            return False, 0, "Verified delivery is required by current policy.", policy_data["policy_version"]
        try:
            age = (date.today() - date.fromisoformat(order["delivered_at"][:10])).days
        except (ValueError, TypeError):
            return False, 0, "Delivery date could not be verified.", policy_data["policy_version"]
        eligible = 0 <= age <= int(policy["window_days_from_delivery"])
        return eligible, int(order["amount_cents"]) if eligible else 0, (
            "Within configured delivery window." if eligible else "Outside configured refund window."), policy_data["policy_version"]

    @staticmethod
    def _policy_fingerprint():
        data = json.loads((PROJECT_ROOT / "data" / "company_policies.json").read_text(encoding="utf-8"))
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @staticmethod
    def _remaining_balance(db, order_id):
        order = db.execute("SELECT amount_cents FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        refunded = db.execute("SELECT COALESCE(SUM(amount_cents), 0) AS total FROM refunds WHERE order_id = ? AND refund_status IN ('requested', 'simulated')", (order_id,)).fetchone()["total"]
        reserved = db.execute("SELECT COALESCE(SUM(requested_amount_cents), 0) AS total FROM refund_approvals WHERE order_id = ? AND approval_status IN ('pending', 'approved') AND execution_status != 'simulated'", (order_id,)).fetchone()["total"]
        return max(0, int(order["amount_cents"]) - int(refunded) - int(reserved))

    def create_request(self, *, session_id: str, thread_id: str, case_id: str, customer_id: str,
                       order_id: str, reason: str, requested_amount_cents: Optional[int] = None,
                       evidence: Optional[dict] = None) -> ApprovalRecord:
        for label, value in (("session_id", session_id), ("thread_id", thread_id), ("case_id", case_id), ("customer_id", customer_id), ("order_id", order_id)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{label} is required")
        idempotency_key = f"simulated-refund:{case_id}:{order_id}"
        approval_id = "APR-" + uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key).hex[:20]
        now = _now()
        db = connect(self._path())
        try:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT * FROM refund_approvals WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if prior:
                existing = _record(prior)
                if (existing.customer_id, existing.order_id, existing.session_id, existing.thread_id) != (customer_id, order_id, session_id, thread_id):
                    raise PermissionError("Approval idempotency key does not match the trusted workflow")
                db.commit()
                return existing
            order = self._verified_order(db, customer_id, order_id)
            eligible, max_amount, eligibility_reason, policy_version = self._eligible(order)
            if not eligible:
                raise ValueError(eligibility_reason)
            remaining = min(max_amount, self._remaining_balance(db, order_id))
            amount = remaining if requested_amount_cents is None else requested_amount_cents
            if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0 or amount > remaining:
                raise ValueError("Requested refund amount exceeds the verified refundable balance")
            ticket_digest = hashlib.sha256(f"{customer_id}:{case_id}".encode()).hexdigest()[:20]
            ticket_id = "T-" + ticket_digest
            ticket_key = "case-" + ticket_digest
            ticket = db.execute("SELECT * FROM support_tickets WHERE idempotency_key = ?", (ticket_key,)).fetchone()
            if ticket is None:
                db.execute("INSERT INTO support_tickets (ticket_id, customer_id, order_id, complaint_type, description, priority, sentiment, ticket_status, idempotency_key, created_at, updated_at) VALUES (?, ?, ?, 'refund_request', ?, 'normal', 'neutral', 'pending_approval', ?, ?, ?)",
                           (ticket_id, customer_id, order_id, reason[:1000], ticket_key, now, now))
            else:
                ticket_id = ticket["ticket_id"]
                if ticket["customer_id"] != customer_id or ticket["order_id"] not in (None, order_id):
                    raise PermissionError("Existing case ticket does not match this refund request")
                db.execute("UPDATE support_tickets SET order_id = COALESCE(order_id, ?), complaint_type = 'refund_request', ticket_status = 'pending_approval', updated_at = ? WHERE ticket_id = ?", (order_id, now, ticket_id))
            verified_evidence = {
                "policy_version": policy_version, "eligibility": True,
                "eligibility_summary": eligibility_reason, "payment_status": order["payment_status"],
                "order_status": order["order_status"], "delivered_at": order["delivered_at"],
                "order_amount_cents": int(order["amount_cents"]), "available_balance_cents": remaining,
                "currency": order["currency"], "tool_evidence": evidence or {},
                "policy_fingerprint": self._policy_fingerprint(),
            }
            expires = (datetime.now(timezone.utc) + timedelta(hours=self.approval_ttl_hours)).isoformat()
            db.execute("INSERT INTO refund_approvals (approval_id, session_id, thread_id, case_id, customer_id, order_id, ticket_id, action_type, requested_amount_cents, currency, reason, evidence_json, approval_status, requested_at, execution_status, idempotency_key, expires_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'simulated_refund', ?, ?, ?, ?, 'pending', ?, 'not_started', ?, ?, ?, ?)",
                       (approval_id, session_id, thread_id, case_id, customer_id, order_id, ticket_id, amount,
                        order["currency"], reason[:500], json.dumps(verified_evidence, sort_keys=True), now,
                        idempotency_key, expires, now, now))
            db.execute("INSERT INTO audit_logs (log_id, session_id, customer_id, action, outcome, details, timestamp) VALUES (?, ?, ?, 'refund_approval_requested', 'pending', ?, ?)",
                       ("LOG-" + uuid.uuid4().hex, session_id, customer_id,
                        json.dumps({"approval_id": approval_id, "order_id": order_id, "ticket_id": ticket_id, "amount_cents": amount}, sort_keys=True), now))
            record = _record(db.execute("SELECT * FROM refund_approvals WHERE approval_id = ?", (approval_id,)).fetchone())
            db.commit()
            return record
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def get(self, approval_id: str, supervisor: SupervisorContext) -> ApprovalRecord:
        self.authorization.require_supervisor(supervisor)
        db = connect(self._path())
        try:
            row = db.execute("SELECT * FROM refund_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            if row is None:
                raise KeyError("Approval request was not found")
            if row["approval_status"] == "pending" and row["expires_at"] <= _now():
                with db:
                    db.execute("UPDATE refund_approvals SET approval_status = 'expired', updated_at = ? WHERE approval_id = ? AND approval_status = 'pending'", (_now(), approval_id))
                row = db.execute("SELECT * FROM refund_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            return _record(row)
        finally:
            db.close()

    def get_for_workflow(self, approval_id: str, *, session_id: str, thread_id: str, case_id: str) -> ApprovalRecord:
        """Internal graph check: bind persisted decision to the saved workflow."""
        db = connect(self._path())
        try:
            row = db.execute("SELECT * FROM refund_approvals WHERE approval_id = ? AND session_id = ? AND thread_id = ? AND case_id = ?",
                             (approval_id, session_id, thread_id, case_id)).fetchone()
            if row is None:
                raise PermissionError("Approval does not match the saved session, thread, and case")
            if row["approval_status"] == "pending" and row["expires_at"] <= _now():
                with db:
                    db.execute("UPDATE refund_approvals SET approval_status = 'expired', updated_at = ? WHERE approval_id = ? AND approval_status = 'pending'", (_now(), approval_id))
                row = db.execute("SELECT * FROM refund_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            return _record(row)
        finally:
            db.close()

    def has_pending_for_session(self, session_id: str) -> bool:
        db = connect(self._path())
        try:
            return db.execute("SELECT 1 FROM refund_approvals WHERE session_id = ? AND approval_status = 'pending' AND expires_at > ? LIMIT 1",
                              (session_id, _now())).fetchone() is not None
        finally:
            db.close()

    def record_event(self, *, approval_id: str, action: str, outcome: str, details: Optional[dict] = None) -> None:
        db = connect(self._path())
        try:
            row = db.execute("SELECT session_id, customer_id FROM refund_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            if row is None:
                raise KeyError("Approval request was not found")
            with db:
                db.execute("INSERT INTO audit_logs (log_id, session_id, customer_id, action, outcome, details, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
                           ("LOG-" + uuid.uuid4().hex, row["session_id"], row["customer_id"], action, outcome,
                            json.dumps(details or {}, sort_keys=True), _now()))
        finally:
            db.close()

    def record_rejection(self, approval_id: str, *, session_id: str, thread_id: str, case_id: str) -> ApprovalRecord:
        approval = self.get_for_workflow(approval_id, session_id=session_id, thread_id=thread_id, case_id=case_id)
        if approval.approval_status != "rejected":
            raise ValueError("A persisted rejection is required")
        db = connect(self._path())
        try:
            with db:
                db.execute("UPDATE support_tickets SET ticket_status = 'resolved', resolution = ?, updated_at = ? WHERE ticket_id = ? AND customer_id = ?",
                           ("Refund request was not approved. No refund was issued.", _now(), approval.ticket_id, approval.customer_id))
                db.execute("INSERT INTO audit_logs (log_id, session_id, customer_id, action, outcome, details, timestamp) VALUES (?, ?, ?, 'refund_rejected', 'rejected', ?, ?)",
                           ("LOG-" + uuid.uuid4().hex, session_id, approval.customer_id,
                            json.dumps({"approval_id": approval_id}, sort_keys=True), _now()))
            return approval
        finally:
            db.close()

    def list_pending(self, supervisor: SupervisorContext, *, limit: int = 50) -> list[ApprovalRecord]:
        self.authorization.require_supervisor(supervisor)
        if not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        db = connect(self._path())
        try:
            now = _now()
            db.execute("UPDATE refund_approvals SET approval_status = 'expired', updated_at = ? WHERE approval_status = 'pending' AND expires_at <= ?", (now, now))
            db.commit()
            return [_record(row) for row in db.execute("SELECT * FROM refund_approvals WHERE approval_status = 'pending' ORDER BY requested_at LIMIT ?", (limit,))]
        finally:
            db.close()

    def list_recoverable(self, supervisor: SupervisorContext, *, limit: int = 50) -> list[ApprovalRecord]:
        """List decided actions that have not reached a terminal simulated outcome."""
        self.authorization.require_supervisor(supervisor)
        if not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        db = connect(self._path())
        try:
            return [_record(row) for row in db.execute(
                "SELECT * FROM refund_approvals WHERE approval_status IN ('approved', 'rejected', 'expired', 'cancelled') AND execution_status != 'simulated' ORDER BY decided_at, requested_at LIMIT ?",
                (limit,))]
        finally:
            db.close()

    def decide(self, approval_id: str, decision: ApprovalDecision, supervisor: SupervisorContext) -> ApprovalRecord:
        try:
            trusted = self.authorization.require_supervisor(supervisor)
        except PermissionError:
            db = connect(self._path())
            try:
                row = db.execute("SELECT session_id, customer_id FROM refund_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
                if row:
                    with db:
                        db.execute("INSERT INTO audit_logs (log_id, session_id, customer_id, action, outcome, details, timestamp) VALUES (?, ?, ?, 'approval_authorization_denied', 'denied', ?, ?)",
                                   ("LOG-" + uuid.uuid4().hex, row["session_id"], row["customer_id"],
                                    json.dumps({"approval_id": approval_id}, sort_keys=True), _now()))
            finally:
                db.close()
            raise
        now = _now()
        db = connect(self._path())
        try:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT * FROM refund_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            if current is None:
                raise KeyError("Approval request was not found")
            if current["approval_status"] != "pending":
                raise ValueError("Only a pending approval can receive a decision")
            if current["expires_at"] <= now:
                db.execute("UPDATE refund_approvals SET approval_status = 'expired', updated_at = ? WHERE approval_id = ? AND approval_status = 'pending'", (now, approval_id))
                db.commit()
                raise ValueError("Approval request has expired")
            cursor = db.execute("UPDATE refund_approvals SET approval_status = ?, decided_at = ?, decided_by = ?, decision_reason = ?, updated_at = ? WHERE approval_id = ? AND approval_status = 'pending' AND expires_at > ?",
                                (decision.decision, now, trusted.supervisor_id, decision.reason.strip(), now, approval_id, now))
            if cursor.rowcount != 1:
                raise ValueError("Approval request was already decided or expired")
            db.execute("INSERT INTO audit_logs (log_id, session_id, customer_id, action, outcome, details, timestamp) VALUES (?, ?, ?, 'supervisor_approval_decided', ?, ?, ?)",
                       ("LOG-" + uuid.uuid4().hex, current["session_id"], current["customer_id"], decision.decision,
                        json.dumps({"approval_id": approval_id, "supervisor_id": trusted.supervisor_id}, sort_keys=True), now))
            record = _record(db.execute("SELECT * FROM refund_approvals WHERE approval_id = ?", (approval_id,)).fetchone())
            db.commit()
            record_decision(record)
            return record
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
