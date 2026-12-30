"""Authenticated entry points for the two local Streamlit portals."""
from dataclasses import dataclass
import hmac
import os
import re
import secrets
from threading import RLock
from time import monotonic
from typing import Optional

from database import repository as repo
from database.connection import connection_scope
from services.analytics import load_support_analytics
from services.authorization_service import AuthorizationService
from services.approval_service import ApprovalDecision


@dataclass(frozen=True)
class Identity:
    account: str
    role: str
    connection: str
    expires: float
    order_id: Optional[str] = None

    @property
    def guest(self):
        return self.role == "Customer" and self.order_id is None

    @property
    def supervisor_id(self):
        if self.role != "Supervisor":
            raise PermissionError
        return self.account


class PortalAuthorization(AuthorizationService):
    """Opaque login handles. Only the server supplies the current connection ID."""
    def __init__(self, configuration, connection_id, role):
        super().__init__(configuration)
        if role not in {"Customer", "Supervisor"}:
            raise ValueError("Unknown portal role")
        self._role = role
        self._connection = connection_id
        self._database = configuration.database_path
        self._sessions = {}
        self._lock = RLock()

    def authenticate_supervisor_cli(self, configured_id):
        raise PermissionError("CLI identities cannot sign in to the web application.")

    def begin_order(self, value):
        if self._role != "Customer":
            raise PermissionError
        order = value.strip().upper()
        if not re.fullmatch(r"ORD[0-9]{4}", order):
            raise ValueError("Invalid order")
        with connection_scope(self._database) as db:
            row = db.execute("""SELECT o.customer_id FROM orders o JOIN customers c
                ON c.customer_id=o.customer_id WHERE o.order_id=? AND c.account_status='active'""",
                (order,)).fetchone()
        if not row:
            raise ValueError("Invalid order")
        return self._issue(row["customer_id"], order)

    def begin_guest(self):
        if self._role != "Customer":
            raise PermissionError
        return self._issue("guest_" + secrets.token_hex(16))

    def login(self, account, passcode):
        """The separate supervisor CLI still requires its configured secret."""
        expected = os.getenv("SUPERVISOR_UI_PASSCODE")
        if (self._role != "Supervisor" or account not in self._allowed
                or account != os.getenv("SUPERVISOR_UI_ID", "SUP-DEMO-001")
                or not expected or not expected.strip()
                or not hmac.compare_digest(expected.encode(), passcode.encode())):
            raise PermissionError
        return self._issue(account)

    def _issue(self, account, order_id=None):
        now = monotonic()
        connection = self._connection()
        if not connection:
            raise PermissionError
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions = {k: v for k, v in self._sessions.items() if v.expires > now}
            self._sessions[token] = Identity(account, self._role, connection, now + 1800, order_id)
        return token

    def verify(self, token, role=None):
        with self._lock:
            identity = self._sessions.get(token) if isinstance(token, str) else None
            if (not identity or identity.role != self._role or identity.connection != self._connection()
                    or identity.expires <= monotonic() or (role and identity.role != role)):
                raise PermissionError("Sign in with an authorized account.")
            return identity

    def require_supervisor(self, token):
        return self.verify(token, "Supervisor")

    def logout(self, token):
        with self._lock:
            self.verify(token)
            del self._sessions[token]


class Portal:
    """No customer operation accepts a caller-supplied owner or role."""
    def __init__(self, backend, token):
        self._app = backend
        self._auth = backend.authorization
        self._token = token
        self._path = backend.configuration.database_path

    def identity(self):
        return self._auth.verify(self._token)

    def switch_guest_to_order(self, value):
        if not self._customer().guest:
            raise PermissionError
        token = self._auth.begin_order(value)
        self._auth.logout(self._token)
        return token

    def _customer(self, session=None):
        identity = self._auth.verify(self._token, "Customer")
        if session is not None:
            record = self._app.get_conversation(session, identity.account)
            if record.order_id != identity.order_id:
                raise PermissionError
        return identity

    def _order(self):
        identity = self._customer()
        if identity.guest:
            raise PermissionError
        return identity

    def _supervisor(self):
        self._auth.require_supervisor(self._token)
        return self._token

    def orders(self):
        identity = self._order()
        row = repo.get_customer_order(identity.account, identity.order_id, self._path)
        if not row:
            raise PermissionError
        return [{key: row[key] for key in ("order_id", "product_name", "quantity", "order_status",
                                           "payment_status", "order_date", "delivered_at")}]

    def conversations(self):
        identity = self._customer()
        return self._app.list_conversations(identity.account, order_id=identity.order_id)

    def new(self):
        identity = self._customer()
        return self._app.create_conversation(identity.account, order_id=identity.order_id).session_id

    def messages(self, session):
        return self._app.get_messages(session, self._customer(session).account)

    def status(self, session):
        info = self._app.get_state_summary(session, self._customer(session).account)
        # A Streamlit resource cached before the ticket badge was added can
        # still return the previous summary. Only the badge is optional.
        summary = {k: info[k] for k in ("case_status", "ticket_ids", "approval_status", "incomplete_workflow")}
        summary["ticket_status"] = info.get("ticket_status")
        summary["complaint_type"] = info.get("complaint_type")
        return summary

    def send(self, session, complaint, turn_id):
        result = self._app.invoke(session, self._customer(session).account, complaint, turn_id=turn_id)
        return result.case_status, bool(result.active_model and not result.error)

    def tickets(self):
        identity = self.identity()
        owner = None if identity.role == "Supervisor" else self._order().account
        rows = repo.list_support_tickets(self._path, customer_id=owner, order_id=identity.order_id)
        for row in rows:
            row.pop("idempotency_key", None)
            if owner:
                row.pop("customer_id", None)
        return rows

    def refunds(self):
        identity = self._order()
        owner, order = identity.account, identity.order_id
        with connection_scope(self._path) as db:
            return [dict(row) for row in db.execute("""
                SELECT a.order_id, a.ticket_id, a.requested_amount_cents AS cents, a.currency,
                       CASE WHEN r.refund_id IS NOT NULL AND r.refund_status='simulated'
                                 AND a.execution_status='simulated' THEN 'simulated'
                            WHEN a.approval_status='approved' THEN 'approved · execution unconfirmed'
                            WHEN a.approval_status='pending' AND julianday(a.expires_at)<=julianday('now')
                                 THEN 'expired'
                            ELSE a.approval_status END AS status, a.requested_at
                FROM refund_approvals a JOIN orders o ON o.order_id=a.order_id
                LEFT JOIN refunds r ON r.refund_id=a.refund_id AND r.idempotency_key=a.idempotency_key
                WHERE a.customer_id=? AND o.customer_id=? AND o.order_id=?
                UNION ALL
                SELECT r.order_id,r.ticket_id,r.amount_cents,o.currency,r.refund_status,r.created_at
                FROM refunds r JOIN orders o ON o.order_id=r.order_id
                WHERE o.customer_id=? AND o.order_id=? AND NOT EXISTS
                    (SELECT 1 FROM refund_approvals a WHERE a.idempotency_key=r.idempotency_key)
                ORDER BY requested_at DESC""", (owner, owner, order, owner, order))]

    def settings(self):
        self._supervisor()
        config = self._app.configuration
        return {
            "Primary model": config.primary_model,
            "Fallback model": (config.fallback_model if config.max_model_fallbacks else None) or "Disabled",
            "OpenRouter credentials": "Configured" if config.openrouter_api_key else "Missing",
            "Persistent checkpoints": "Connected" if self._app.checkpoints.connection_open else "Unavailable",
            "Maximum agent steps": str(config.max_agent_steps),
            "Maximum tool retries": str(config.max_tool_retries),
        }

    def analytics(self):
        self._supervisor()
        return load_support_analytics(self._path)

    def sessions(self):
        self._supervisor()
        with connection_scope(self._app.checkpoints.path) as db:
            return [dict(row) for row in db.execute(
                "SELECT session_id,customer_id,status,updated_at FROM memory_sessions ORDER BY updated_at DESC LIMIT 200")]

    def activity(self, session, customer):
        self._supervisor()
        return self._app.get_execution_summary(session, customer)

    def manage_ticket(self, ticket_id, status, resolution):
        self._supervisor()
        if status not in {"in_progress", "resolved"} or not resolution.strip():
            raise ValueError("Supply a support note and a valid status.")
        with connection_scope(self._path) as db, db:
            changed = db.execute("""UPDATE support_tickets SET ticket_status=?, resolution=?, updated_at=datetime('now')
                WHERE ticket_id=? AND ticket_status IN ('open','in_progress','escalated')
                AND NOT EXISTS (SELECT 1 FROM refund_approvals WHERE ticket_id=support_tickets.ticket_id)""",
                (status, resolution.strip()[:1000], ticket_id))
            if changed.rowcount != 1:
                raise ValueError("Ticket unavailable or managed by a refund workflow.")

    def approval_details(self, approval_id):
        self._supervisor()
        with connection_scope(self._path) as db:
            row = db.execute("""SELECT c.name, o.product_name FROM refund_approvals a
                JOIN orders o ON o.order_id=a.order_id AND o.customer_id=a.customer_id
                JOIN customers c ON c.customer_id=a.customer_id
                WHERE a.approval_id=? AND a.approval_status='pending'""", (approval_id,)).fetchone()
        return dict(row) if row else None

    def queue(self):
        token = self._supervisor()
        pending = self._app.approvals.list_pending(token)
        recovery = []
        for item in self._app.approvals.list_recoverable(token):
            try:
                state = self._app.get_state_summary(item.session_id, item.customer_id)
            except (KeyError, PermissionError):
                continue
            if state["case_id"] == item.case_id and state["incomplete_workflow"]:
                recovery.append(item)
        return pending, recovery

    def decide(self, approval_id, decision, reason):
        token = self._supervisor()
        if not reason.strip():
            raise ValueError("A reason is required.")
        choice = ApprovalDecision(decision=decision, reason=reason.strip())
        return self._finish(approval_id, token, choice)

    def resume(self, approval_id):
        token = self._supervisor()
        return self._finish(approval_id, token, None)

    def _finish(self, approval_id, token, decision):
        result = self._app.resume_approval(approval_id, token, decision=decision)
        item = self._app.approvals.get(approval_id, token)
        if item.approval_status == "rejected" and not item.refund_id and result.approval_status == "rejected":
            return "Rejection recorded. No refund was issued."
        if item.approval_status == "approved" and item.execution_status == "simulated" and item.refund_id:
            refund = repo.get_refund_request(item.customer_id, item.refund_id, self._path)
            if (refund and refund["refund_status"] == "simulated" and refund["order_id"] == item.order_id
                    and refund["idempotency_key"] == item.idempotency_key
                    and refund["amount_cents"] == item.requested_amount_cents
                    and result.refund_id == item.refund_id):
                return f"Verified simulated refund {item.refund_id}. No real payment was processed."
        raise ValueError("Decision recorded. Execution needs review.")
