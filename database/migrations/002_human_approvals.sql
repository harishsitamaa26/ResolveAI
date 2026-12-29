CREATE TABLE IF NOT EXISTS refund_approvals (
    approval_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    ticket_id TEXT NOT NULL REFERENCES support_tickets(ticket_id),
    action_type TEXT NOT NULL CHECK(action_type = 'simulated_refund'),
    requested_amount_cents INTEGER NOT NULL CHECK(requested_amount_cents > 0),
    currency TEXT NOT NULL CHECK(length(currency) = 3),
    reason TEXT NOT NULL,
    evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json)),
    approval_status TEXT NOT NULL CHECK(approval_status IN ('pending', 'approved', 'rejected', 'expired', 'cancelled')),
    requested_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by TEXT,
    decision_reason TEXT,
    execution_status TEXT NOT NULL CHECK(execution_status IN ('not_started', 'pending', 'processing', 'failed', 'uncertain', 'blocked', 'simulated')),
    idempotency_key TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    refund_id TEXT UNIQUE REFERENCES refunds(refund_id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(case_id, action_type, order_id)
);

CREATE INDEX IF NOT EXISTS idx_refund_approvals_pending ON refund_approvals(approval_status, requested_at);
CREATE INDEX IF NOT EXISTS idx_refund_approvals_customer ON refund_approvals(customer_id, requested_at);
CREATE INDEX IF NOT EXISTS idx_refund_approvals_thread ON refund_approvals(thread_id, case_id);
