"""Real SQLite support metrics for the local dashboard."""
import pandas as pd

from database.connection import connect


def load_support_analytics(database_path) -> dict:
    db = connect(database_path)
    try:
        tickets = pd.read_sql_query(
            "SELECT ticket_id, customer_id, order_id, complaint_type, priority, ticket_status, idempotency_key, created_at, updated_at FROM support_tickets",
            db)
        approval_rows = db.execute("""SELECT
            SUM(CASE WHEN approval_status = 'pending' THEN 1 ELSE 0 END) AS pending,
            SUM(CASE WHEN approval_status = 'approved' THEN 1 ELSE 0 END) AS approved,
            SUM(CASE WHEN approval_status = 'rejected' THEN 1 ELSE 0 END) AS rejected
            FROM refund_approvals""").fetchone()
        completed = db.execute("SELECT COUNT(*) FROM refunds WHERE refund_status = 'simulated'").fetchone()[0]
    finally:
        db.close()

    if tickets.empty:
        tickets = pd.DataFrame(columns=["ticket_id", "customer_id", "order_id", "complaint_type", "priority", "ticket_status", "idempotency_key", "created_at", "updated_at"])
    statuses = tickets.get("ticket_status", pd.Series(dtype=str))
    resolved = int(statuses.isin(["resolved", "closed"]).sum())
    total = int(len(tickets))
    seeded = tickets["idempotency_key"].fillna("").str.startswith("seed-ticket-") if total else pd.Series(dtype=bool)
    return {
        "total_tickets": total,
        "open_tickets": int(statuses.isin(["open", "in_progress", "pending_approval"]).sum()),
        "resolved_tickets": int(statuses.isin(["resolved", "closed"]).sum()),
        "escalated_tickets": int(statuses.eq("escalated").sum()),
        "pending_approvals": int(approval_rows["pending"] or 0),
        "approved_requests": int(approval_rows["approved"] or 0),
        "rejected_requests": int(approval_rows["rejected"] or 0),
        "completed_simulated_refunds": int(completed),
        "resolution_rate": (resolved / total * 100) if total else 0.0,
        "seeded_ticket_count": int(seeded.sum()),
        "new_ticket_count": int((~seeded).sum()) if total else 0,
        "complaint_distribution": tickets["complaint_type"].value_counts().rename_axis("complaint_type").reset_index(name="count") if total else pd.DataFrame(columns=["complaint_type", "count"]),
        "priority_distribution": tickets["priority"].value_counts().rename_axis("priority").reset_index(name="count") if total else pd.DataFrame(columns=["priority", "count"]),
        "tickets": tickets,
    }
