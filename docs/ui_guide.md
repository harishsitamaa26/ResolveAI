# ResolveAI local demonstration

Use fictional records on one trusted macOS or Linux machine. Configure OpenRouter in the private `.env` as described in the [README](../README.md). Keep `MEMORY_ENABLED=true`. For a fresh database run `.venv/bin/python -m database.seed_data` once. Both processes use the same database and checkpoint paths. Neither seeds automatically.

## Start the two portals

In separate terminals at the project root, start the [customer portal](http://127.0.0.1:8501) and [admin dashboard](http://127.0.0.1:8502).

    .venv/bin/python -m streamlit run customer_app.py --server.port 8501 --server.address 127.0.0.1

    RESOLVEAI_LOCAL_DEMO_ADMIN=1 .venv/bin/python -m streamlit run admin_app.py --server.port 8502 --server.address 127.0.0.1

The inline flag explicitly enables password-free supervisor access for this process. The configured `SUPERVISOR_UI_ID` must belong to `SUPERVISOR_IDS`. Missing opt-in or a different bind address disables the dashboard. Stop the admin server with Ctrl+C after the demonstration. Closing a browser tab leaves the server running.

**Anyone with access to the local admin portal can act as the supervisor.** Never expose it through a tunnel, proxy, port forwarding or shared machine. The separate CLI continues to require `SUPERVISOR_UI_PASSCODE`.

## Customer access

- **Continue with order number** validates an active fictional order owner and opens the selected order. Try `ORD1001`. The order number alone gives access to that order's history. This is a classroom convenience with no identity verification. Never use real records or personal information.
- **Continue as guest** creates a unique conversation and thread with only the read-only policy tool. Send a fictional order number by itself in chat to open that order after validation. When the assistant asks for an order number for a refund request, entering it automatically continues that request. If you opened the order first, send your request once. Both paths check eligibility and create a ticket for supervisor review on eligible requests. The guest transcript stays separate. **Enter order number** instead returns to the welcome screen without transferring the request.
- Open the profile icon for **New conversation**, conversation history and **End session**. Quick actions fill an editable draft. Review the message and send it with the paper-plane button. **New conversation** starts fresh within the current scope. Select an earlier conversation to restore messages. **End session** revokes the handle and clears browser session state. Saved SQLite history remains. Guest identities cannot be reopened from the welcome screen. Legacy conversations without an order binding stay out of customer history.
- Server-issued handles expire after 30 minutes and are tied to one Streamlit connection. Both chat modes use the configured live models and can consume credits. Use only fictional information.

## Verify delivery before a damage claim

Start a new conversation with `ORD1011` and ask “Where is my order?” For guest access, send the order number separately when prompted. Tracking checks the saved carrier status and estimate against the current date. An overdue estimate is shown as historical, with an existing active delivery ticket when available. The demo uses SQLite carrier data and does not contact an external carrier.

Try “My order arrived damaged. What are my options?” If delivery is unverified, the agent asks about physical receipt. A negative answer leaves the damage claim unopened. Confirmation routes the discrepancy for human verification without changing the delivery record or approving a refund. Sensitive complaints still go directly to review.

Seeded dates are relative to the seed date. In a fresh database, `ORD1011` is overdue, `ORD1016` is due on the seed date and `ORD1003` has a future estimate. The calendar advances naturally. Seeding again preserves existing rows.

## Demonstrate a refund

If a simulated refund already covers the order, chat confirms it without creating another ticket or approval. If a request already covers the remaining balance, chat reports that request instead. After a partial refund, start a new conversation to request the remaining balance. It requires a new eligibility check and supervisor decision.

1. Enter `ORD1008` and check **My Orders**. Eligibility depends on delivery date, payment, prior refunds and pending reservations.
2. Ask for a refund in Chat. An eligible request creates a ticket and a pending review. The graph pauses at its saved interrupt. An escalation by itself does not create a refund approval.
3. On port 8502 open **Approvals** and select **Refresh queue**. Choose **Approve** or **Reject** to open the review form. Check the evidence, enter a reason and select the confirmation checkbox. Only the final confirmation saves the decision. Use the shield icon to view settings. The app records the decision and resumes the matching conversation. The restricted service rechecks eligibility before any simulated refund. No real payments occur.
4. On port 8501 open **My Orders**, then select **Refresh status** under **Refund status**. Refresh reads the database without resubmission. Check **My Tickets** for the outcome. Supervisor decision reasons remain internal. Ordinary ticket resolution notes are visible to customers.

See [storage and recovery](memory_architecture.md). Run `.venv/bin/python -m pytest -q` for offline tests with temporary databases and mocked model calls.
