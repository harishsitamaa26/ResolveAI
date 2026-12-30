"""Restricted simulated refund transaction; never calls a payment provider."""
import json
import sqlite3
import uuid

from database.connection import connect
from services.delivery_rules import shipment_in_transaction
from services.approval_service import ApprovalService, _now


class RefundExecutionService:
    def __init__(self, database_path=None):
        self.database_path = database_path
        self.approvals = ApprovalService(database_path, initialize_schema=False)

    def execute_approved(self, *, approval_id: str, session_id: str, thread_id: str,
                         customer_id: str, case_id: str,
                         order_id: str, amount_cents: int, currency: str) -> dict:
        db = connect(self.database_path)
        try:
            db.execute("BEGIN IMMEDIATE")
            approval = db.execute("SELECT * FROM refund_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            if approval is None:
                raise PermissionError("Persisted approval was not found")
            if approval["customer_id"] != customer_id or approval["case_id"] != case_id:
                raise PermissionError("Approval does not belong to this trusted customer case")
            if approval["session_id"] != session_id or approval["thread_id"] != thread_id:
                raise PermissionError("Approval does not belong to this trusted workflow thread")
            if approval["order_id"] != order_id or approval["requested_amount_cents"] != amount_cents or approval["currency"] != currency:
                raise PermissionError("Approved action does not match the exact persisted request")
            if approval["approval_status"] != "approved":
                raise PermissionError("Persisted supervisor approval is required")
            if approval["execution_status"] == "simulated":
                refund = db.execute("SELECT * FROM refunds WHERE refund_id = ?", (approval["refund_id"],)).fetchone()
                if refund is None:
                    raise RuntimeError("Completed approval has no matching simulated refund record")
                db.execute("INSERT INTO audit_logs (log_id, session_id, customer_id, action, outcome, details, timestamp) VALUES (?, ?, ?, 'refund_duplicate_execution_prevented', 'existing_result_returned', ?, ?)",
                           ("LOG-" + uuid.uuid4().hex, session_id, customer_id,
                            json.dumps({"approval_id": approval_id, "refund_id": approval["refund_id"]}, sort_keys=True), _now()))
                db.commit()
                return {"status": "simulated", "refund": dict(refund), "already_executed": True}
            if approval["execution_status"] in {"processing", "uncertain"}:
                prior = db.execute("SELECT * FROM refunds WHERE idempotency_key = ?", (approval["idempotency_key"],)).fetchone()
                if prior and prior["amount_cents"] == approval["requested_amount_cents"]:
                    db.execute("UPDATE refund_approvals SET execution_status = 'simulated', refund_id = ?, updated_at = ? WHERE approval_id = ?", (prior["refund_id"], _now(), approval_id))
                    db.commit()
                    return {"status": "simulated", "refund": dict(prior), "already_executed": True}
                db.execute("UPDATE refund_approvals SET execution_status = 'not_started', updated_at = ? WHERE approval_id = ?", (_now(), approval_id))
                approval = db.execute("SELECT * FROM refund_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            now = _now()
            if approval["expires_at"] <= now:
                db.execute("UPDATE refund_approvals SET approval_status = 'expired', execution_status = 'blocked', updated_at = ? WHERE approval_id = ?", (now, approval_id))
                db.commit()
                return {"status": "blocked", "reason": "Approval expired before execution."}
            order = db.execute("SELECT * FROM orders WHERE order_id = ? AND customer_id = ?", (order_id, customer_id)).fetchone()
            if order is None:
                raise PermissionError("Order could not be verified for this customer")
            eligible, maximum, policy_reason, policy_version = self.approvals._eligible(dict(order), shipment_in_transaction(db, order_id))
            evidence = json.loads(approval["evidence_json"])
            request_still_matches = (
                int(order["amount_cents"]) == evidence.get("order_amount_cents")
                and order["currency"] == evidence.get("currency")
                and order["payment_status"] == evidence.get("payment_status")
                and order["order_status"] == evidence.get("order_status")
                and order["delivered_at"] == evidence.get("delivered_at")
                and policy_version == evidence.get("policy_version")
                and self.approvals._policy_fingerprint() == evidence.get("policy_fingerprint")
            )
            refunded = db.execute("SELECT COALESCE(SUM(amount_cents), 0) AS total FROM refunds WHERE order_id = ? AND refund_status IN ('requested', 'simulated')", (order_id,)).fetchone()["total"]
            reserved = db.execute("SELECT COALESCE(SUM(requested_amount_cents), 0) AS total FROM refund_approvals WHERE order_id = ? AND approval_status IN ('pending', 'approved') AND execution_status != 'simulated' AND approval_id != ?", (order_id, approval_id)).fetchone()["total"]
            balance = max(0, int(order["amount_cents"]) - int(refunded) - int(reserved))
            if not eligible or not maximum or amount_cents > balance or order["currency"] != currency or not request_still_matches:
                db.execute("UPDATE refund_approvals SET execution_status = 'blocked', updated_at = ? WHERE approval_id = ?", (now, approval_id))
                db.execute("UPDATE support_tickets SET ticket_status = 'pending_approval', updated_at = ? WHERE ticket_id = ?", (now, approval["ticket_id"]))
                db.execute("INSERT INTO audit_logs (log_id, session_id, customer_id, action, outcome, details, timestamp) VALUES (?, ?, ?, 'simulated_refund_blocked', 'revalidation_failed', ?, ?)",
                           ("LOG-" + uuid.uuid4().hex, approval["session_id"], customer_id,
                            json.dumps({"approval_id": approval_id, "policy_version": policy_version}, sort_keys=True), now))
                db.commit()
                return {"status": "blocked", "reason": "Current order or policy details changed; renewed human review is required."}
            refund_id = "REF-" + uuid.uuid5(uuid.NAMESPACE_URL, approval["idempotency_key"]).hex[:20]
            db.execute("INSERT INTO refunds (refund_id, order_id, ticket_id, amount_cents, reason, approval_status, refund_status, approved_by, approved_at, idempotency_key, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'approved', 'simulated', ?, ?, ?, ?, ?)",
                       (refund_id, order_id, approval["ticket_id"], amount_cents, approval["reason"],
                        approval["decided_by"], approval["decided_at"], approval["idempotency_key"], now, now))
            total = int(refunded) + amount_cents
            payment_status = "refunded" if total >= int(order["amount_cents"]) else "partially_refunded"
            db.execute("UPDATE orders SET payment_status = ?, updated_at = ? WHERE order_id = ?", (payment_status, now, order_id))
            db.execute("UPDATE refund_approvals SET execution_status = 'simulated', refund_id = ?, updated_at = ? WHERE approval_id = ? AND approval_status = 'approved' AND execution_status != 'simulated'", (refund_id, now, approval_id))
            db.execute("UPDATE support_tickets SET ticket_status = 'resolved', resolution = ?, updated_at = ? WHERE ticket_id = ?", ("Simulated refund recorded after supervisor approval.", now, approval["ticket_id"]))
            db.execute("INSERT INTO audit_logs (log_id, session_id, customer_id, action, outcome, details, timestamp) VALUES (?, ?, ?, 'simulated_refund_executed', 'simulated', ?, ?)",
                       ("LOG-" + uuid.uuid4().hex, approval["session_id"], customer_id,
                        json.dumps({"approval_id": approval_id, "refund_id": refund_id, "order_id": order_id, "amount_cents": amount_cents}, sort_keys=True), now))
            refund = dict(db.execute("SELECT * FROM refunds WHERE refund_id = ?", (refund_id,)).fetchone())
            db.commit()
            return {"status": "simulated", "refund": refund, "already_executed": False}
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def mark_execution_failed(self, approval_id: str, *, session_id: str, thread_id: str) -> None:
        db = connect(self.database_path)
        try:
            with db:
                row = db.execute("SELECT 1 FROM refund_approvals WHERE approval_id = ? AND session_id = ? AND thread_id = ? AND approval_status = 'approved' AND execution_status != 'simulated'",
                                 (approval_id, session_id, thread_id)).fetchone()
                if row:
                    now = _now()
                    db.execute("UPDATE refund_approvals SET execution_status = 'failed', updated_at = ? WHERE approval_id = ?", (now, approval_id))
                    db.execute("INSERT INTO audit_logs (log_id, session_id, action, outcome, details, timestamp) VALUES (?, ?, 'simulated_refund_execution_failed', 'failed', ?, ?)",
                               ("LOG-" + uuid.uuid4().hex, session_id, json.dumps({"approval_id": approval_id}), now))
        finally:
            db.close()

    def mark_execution_uncertain(self, approval_id: str, *, session_id: str, thread_id: str) -> None:
        db = connect(self.database_path)
        try:
            with db:
                db.execute("UPDATE refund_approvals SET execution_status = 'uncertain', updated_at = ? WHERE approval_id = ? AND session_id = ? AND thread_id = ? AND approval_status = 'approved' AND execution_status != 'simulated'",
                           (_now(), approval_id, session_id, thread_id))
                db.execute("INSERT INTO audit_logs (log_id, session_id, action, outcome, details, timestamp) VALUES (?, ?, 'simulated_refund_execution_uncertain', 'reconciliation_required', ?, ?)",
                           ("LOG-" + uuid.uuid4().hex, session_id, json.dumps({"approval_id": approval_id}), _now()))
        finally:
            db.close()
