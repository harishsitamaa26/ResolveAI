PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    email TEXT NOT NULL UNIQUE CHECK (email LIKE '%@example.com'),
    phone TEXT NOT NULL,
    account_status TEXT NOT NULL CHECK (account_status IN ('active', 'suspended', 'closed')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    product_name TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    order_status TEXT NOT NULL CHECK (order_status IN ('processing', 'shipped', 'delivered', 'cancelled', 'returned')),
    order_date TEXT NOT NULL,
    delivered_at TEXT,
    payment_status TEXT NOT NULL CHECK (payment_status IN ('pending', 'paid', 'refunded', 'partially_refunded', 'failed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shipments (
    shipment_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL UNIQUE REFERENCES orders(order_id),
    carrier TEXT NOT NULL,
    tracking_number TEXT NOT NULL UNIQUE,
    shipment_status TEXT NOT NULL CHECK (shipment_status IN ('label_created', 'in_transit', 'delayed', 'delivered', 'lost', 'returned')),
    estimated_delivery TEXT NOT NULL,
    actual_delivery TEXT,
    last_updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS support_tickets (
    ticket_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    order_id TEXT REFERENCES orders(order_id),
    complaint_type TEXT NOT NULL,
    description TEXT NOT NULL CHECK (length(trim(description)) > 0),
    priority TEXT NOT NULL CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
    sentiment TEXT NOT NULL CHECK (sentiment IN ('positive', 'neutral', 'negative', 'very_negative')),
    ticket_status TEXT NOT NULL CHECK (ticket_status IN ('open', 'in_progress', 'pending_approval', 'resolved', 'escalated', 'closed')),
    resolution TEXT,
    escalation_reason TEXT,
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS refunds (
    refund_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    ticket_id TEXT NOT NULL REFERENCES support_tickets(ticket_id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    reason TEXT NOT NULL,
    approval_status TEXT NOT NULL CHECK (approval_status IN ('pending', 'approved', 'rejected')),
    refund_status TEXT NOT NULL CHECK (refund_status IN ('requested', 'simulated', 'cancelled')),
    approved_by TEXT,
    approved_at TEXT,
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (refund_status != 'simulated' OR approval_status = 'approved')
);

CREATE TABLE IF NOT EXISTS audit_logs (
    log_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    customer_id TEXT REFERENCES customers(customer_id),
    action TEXT NOT NULL,
    outcome TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}',
    timestamp TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id);
CREATE INDEX IF NOT EXISTS idx_shipments_order ON shipments(order_id);
CREATE INDEX IF NOT EXISTS idx_tickets_customer_created ON support_tickets(customer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_tickets_order ON support_tickets(order_id);
CREATE INDEX IF NOT EXISTS idx_refunds_order ON refunds(order_id);
CREATE INDEX IF NOT EXISTS idx_audit_customer_time ON audit_logs(customer_id, timestamp);

-- Step 9 additive approval schema. Kept here for fresh databases; the same
-- idempotent statements are also in migrations/002_human_approvals.sql.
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
