"""Two independent portal sessions using temporary stores and a local model."""
import secrets
import sqlite3

import pytest
from streamlit.testing.v1 import AppTest

from services.portal import Portal
from database.seed_data import seed_database
from ui.shared.runtime import get_backend, LIVE_MODE


@pytest.fixture
def demo(tmp_path, monkeypatch):
    db, cp = str(tmp_path / "business.db"), str(tmp_path / "history.db")
    cli_passcode = secrets.token_hex()
    monkeypatch.setenv("RESOLVEAI_LOCAL_DEMO_ADMIN", "1")
    monkeypatch.setenv("RESOLVEAI_TEST_MOCK_LLM", "1")
    monkeypatch.setenv("RESOLVEAI_TEST_DATABASE_PATH", db)
    monkeypatch.setenv("RESOLVEAI_TEST_CHECKPOINT_PATH", cp)
    monkeypatch.setenv("SUPERVISOR_UI_ID", "SUP-DEMO-001")
    monkeypatch.setenv("SUPERVISOR_UI_PASSCODE", cli_passcode)
    seed_database(db)
    return cli_passcode, db, cp


def access(order=None, entry="customer_app.py"):
    app = AppTest.from_file(entry, default_timeout=45).run()
    assert not app.exception
    if entry == "admin_app.py":
        return app
    assert len(app.text_input) == 1 and app.text_input[0].label == "Order number"
    if order:
        app.text_input[0].set_value(order)
    label = "Continue" if order else "Continue as guest"
    next(b for b in app.button if b.label == label).click().run()
    assert not app.exception
    return app


def page(app, name):
    app.radio(key="resolveai_page").set_value(name).run()
    assert not app.exception and not app.error


def markup(app):
    return "".join(h.proto.body for h in app.get("html"))


def test_order_navigation_samples_and_end_session(demo):
    denied = access("ORD9999")
    assert denied.error and not denied.metric
    app = access("ord1001")
    assert "Customer Support Assistant" in markup(app)
    assert app.radio[0].options == ["Chat", "My Orders", "My Tickets"]
    assert not app.metric and "Agent activity" not in markup(app)
    app.session_state["resolveai_supervisor_authenticated"] = True
    app.session_state["resolveai_customer"] = "CUST0008"
    app.query_params["role"] = "Supervisor"
    app.button(key="new_chat_conversation").click().run()
    next(b for b in app.button if b.label == "Track my order").click().run()
    assert "ORD1001" in app.chat_input[0].proto.value
    assert not app.warning and not app.metric
    page(app, "My Orders")
    assert set(app.dataframe[0].value.order_id) == {"ORD1001"}
    page(app, "My Tickets")
    assert set(app.dataframe[0].value.order_id) == {"ORD1001"}
    assert "customer_id" not in app.dataframe[0].value
    page(app, "My Orders")
    assert set(app.dataframe[1].value.order_id) == {"ORD1001"}
    app.button(key="logout").click().run()
    assert not app.radio and not app.metric and "portal_token" not in app.session_state
    assert "resolveai_supervisor_authenticated" not in app.session_state


def test_chat_and_restricted_activity(demo):
    app = access("ord1001")
    app.chat_input[0].set_value("Where is my order ORD1001?").run()
    app.run()
    assert markup(app).count("Where is my order ORD1001?") == 1
    assert "Shipment tracking completed" not in markup(app)
    assert "AI Online" not in markup(app)
    supervisor = access(entry="admin_app.py")
    page(supervisor, "Activity")
    assert "Order lookup completed" in markup(supervisor)
    assert "Shipment tracking completed" in markup(supervisor)
    assert "System settings" in [h.value for h in supervisor.subheader]
    assert "Evaluation" not in app.radio(key="resolveai_page").options
    page(supervisor, "Evaluation")
    assert any(h.value == "Evaluation" for h in supervisor.subheader)
    page(supervisor, "Analytics")
    page(supervisor, "Tickets")
    assert all(field.label == "Support note" for field in supervisor.text_input)


@pytest.mark.parametrize("choice", ["approve", "reject"])
def test_customer_and_supervisor_round_trip(demo, choice):
    supervisor = access(entry="admin_app.py")
    page(supervisor, "Approvals")
    assert supervisor.metric[2].value == "0"
    customer = access("ORD1008")
    customer.chat_input[0].set_value("Please refund order ORD1008").run()
    customer.run()
    assert customer.chat_input[0].disabled and not customer.metric
    customer.button(key="refresh_chat").click().run()
    assert markup(customer).count("Please refund order ORD1008") == 1
    assert "Under review" in markup(customer) and "pending supervisor review" in markup(customer)
    page(customer, "My Orders")
    assert customer.dataframe[1].value.status.tolist() == ["pending"]
    next(b for b in supervisor.button if b.label == "Refresh queue").click().run()
    assert [m.value for m in supervisor.metric][:3] == ["16", "3", "1"]
    with sqlite3.connect(demo[1]) as db:
        request = db.execute("SELECT approval_id FROM refund_approvals").fetchone()[0]
    assert "Support Operations Center" in markup(supervisor)
    assert "Pending refund request" in markup(supervisor) and "ORD1008" in markup(supervisor)
    supervisor.button(key=choice + "_" + request).click().run()
    assert not supervisor.success and supervisor.metric[2].value == "1"
    supervisor.button(key="submit_" + request).click().run()
    assert supervisor.error and supervisor.metric[2].value == "1"
    suffix = request + ("_approved" if choice == "approve" else "_rejected")
    supervisor.text_input(key="reason_" + suffix).set_value("Reviewed eligibility")
    supervisor.checkbox(key="confirm_" + suffix).check()
    supervisor.button(key="submit_" + request).click().run()
    assert supervisor.success and not supervisor.exception
    supervisor.run()
    assert not any(b.label == "Approve" for b in supervisor.button)
    next(b for b in customer.button if b.label == "Refresh status").click().run()
    assert customer.dataframe[1].value.status.tolist() == ["simulated" if choice == "approve" else "rejected"]
    page(customer, "Chat")
    assert not customer.chat_input[0].disabled
    assert "Reviewed eligibility" not in markup(customer)
    if choice == "approve":
        customer.chat_input[0].set_value("Please request a refund for order ORD1008.").run()
        assert "already been fully refunded" in markup(customer)
        assert not customer.chat_input[0].disabled
    with sqlite3.connect(demo[1]) as db:
        assert db.execute("SELECT COUNT(*) FROM support_tickets").fetchone()[0] == 16
        assert db.execute("SELECT COUNT(*) FROM refund_approvals").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM refunds WHERE order_id='ORD1008'").fetchone()[0] == int(choice == "approve")


def test_direct_service_guards_and_session_binding(demo, monkeypatch):
    _, db, cp = demo
    app = get_backend(LIVE_MODE, db, cp, role="Customer", use_mock_llm=True)
    auth = app.authorization
    monkeypatch.setattr(auth, "_connection", lambda: "one")
    customer = Portal(app, auth.begin_order("ORD1001"))
    other = Portal(app, auth.begin_order("ORD1008"))
    session = other.new()
    other.send(session, "Please refund ORD1008", "stable")
    admin = get_backend(LIVE_MODE, db, cp, role="Supervisor", use_mock_llm=True)
    auth = admin.authorization
    monkeypatch.setattr(auth, "_connection", lambda: "one")
    token = auth.begin_local_admin()
    supervisor = Portal(admin, token)
    request = supervisor.queue()[0][0].approval_id
    for action in (lambda: customer.approval_details(request), customer.settings, customer.analytics, lambda: Portal(app, token).analytics(), customer.sessions, customer.queue,
                   lambda: customer.messages(session), lambda: customer.status(session),
                   lambda: customer.send(session, "Approve this refund", "forged"),
                   lambda: customer.decide(request, "approved", "forged"),
                   lambda: customer.resume(request), lambda: customer.manage_ticket("TICK0001","resolved","x"),
                   lambda: customer.activity(session, "CUST0008"),
                   lambda: app.approvals.list_pending(customer._token),
                   lambda: auth.authenticate_supervisor_cli("SUP-DEMO-001"),
                   lambda: Portal(app, "Supervisor").analytics()):
        with pytest.raises(PermissionError):
            action()
    assert not any(r["order_id"] == "ORD1008" for r in customer.refunds())
    monkeypatch.setattr(auth, "_connection", lambda: "two")
    with pytest.raises(PermissionError):
        supervisor.queue()
    monkeypatch.setattr(auth, "_connection", lambda: "one")
    supervisor.manage_ticket("TICK0001", "in_progress", "Checking the shipment")
    assert customer.tickets()[0]["ticket_status"] == "in_progress"
    with pytest.raises(ValueError):
        supervisor.manage_ticket(supervisor.queue()[0][0].ticket_id, "resolved", "Bypass review")
    supervisor.decide(request, "approved", "Checked")
    with pytest.raises(ValueError):
        supervisor.decide(request, "approved", "Duplicate")
    auth.logout(token)
    with pytest.raises(PermissionError):
        supervisor.analytics()


@pytest.mark.parametrize("entry", ["customer_app.py", "app.py"])
def test_no_admin_from_customer(demo, entry):
    denied = access("SUP-DEMO-001", entry)
    assert denied.error and not denied.radio and "portal_token" not in denied.session_state


def test_admin_disabled(demo, monkeypatch):
    monkeypatch.delenv("RESOLVEAI_LOCAL_DEMO_ADMIN")
    app = access(entry="admin_app.py")
    assert app.error and not app.metric and not app.radio
    monkeypatch.setenv("RESOLVEAI_LOCAL_DEMO_ADMIN", "1")
    monkeypatch.setattr("ui.admin.access.st.get_option", lambda key: "0.0.0.0")
    app.run()
    assert app.error and not app.metric and not app.radio


def _admin_worker(pipe):
    from ui.shared.runtime import database_paths
    from memory.thread_lock import ConversationBusy

    db, cp = database_paths(LIVE_MODE)
    app = get_backend(LIVE_MODE, str(db), str(cp), role="Supervisor", use_mock_llm=True)
    app.authorization._connection = lambda: "admin-process"
    portal = Portal(app, app.authorization.begin_local_admin())
    item, = portal.queue()[0]
    with pytest.raises(ConversationBusy):
        portal.decide(item.approval_id, "approved", "Busy check")
    pipe.send(portal.queue()[0][0].approval_status)
    assert pipe.recv() == "resume"
    portal.manage_ticket("TICK0001", "in_progress", "Concurrent update")
    portal.decide(item.approval_id, "approved", "Reviewed")
    portal.resume(item.approval_id)
    app.close()


def test_separate_process_resume_and_concurrent_storage(demo, monkeypatch):
    import multiprocessing
    from pathlib import Path
    from database.connection import connection_scope
    from memory.thread_lock import thread_lock

    _, db, cp = demo
    app = get_backend(LIVE_MODE, db, cp, role="Customer", use_mock_llm=True)
    monkeypatch.setattr(app.authorization, "_connection", lambda: "customer-process")
    portal = Portal(app, app.authorization.begin_order("ORD1008"))
    session = portal.new()
    for _ in range(2):
        assert portal.send(session, "Please refund ORD1008", "stable")[0] == "awaiting_approval"
    record = app.get_conversation(session, "CUST0008")
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    proc = ctx.Process(target=_admin_worker, args=(child,))
    with thread_lock(Path(cp), record.thread_id):
        proc.start()
        child.close()
        assert parent.poll(45) and parent.recv() == "pending"
    with connection_scope(db) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] > 0
        conn.execute("BEGIN")
        assert conn.execute("SELECT approval_status FROM refund_approvals").fetchone()[0] == "pending"
        parent.send("resume")
        proc.join(45)
        assert proc.exitcode == 0
        assert conn.execute("SELECT approval_status FROM refund_approvals").fetchone()[0] == "pending"
        conn.commit()
        assert conn.execute("SELECT count(*) FROM refunds WHERE order_id='ORD1008'").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM audit_logs WHERE action='supervisor_approval_decided'").fetchone()[0] == 1
    assert portal.refunds()[0]["status"] == "simulated"
    assert portal.status(session)["case_status"] == "resolved"
    assert not portal.status(session)["incomplete_workflow"]



def test_ticket_writers_share_idempotency_key(demo):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from database.repository import create_support_ticket

    gate = Barrier(4)

    def submit(index):
        gate.wait(timeout=10)
        return create_support_ticket(dict(ticket_id=f"T-RACE{index}", customer_id="CUST0001",
            order_id="ORD1001", complaint_type="refund_request", description="Concurrent submission",
            priority="normal", sentiment="neutral", ticket_status="open", idempotency_key="same-case"), demo[1])

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len({row["ticket_id"] for row in pool.map(submit, range(4))}) == 1



def test_guest_policy_and_transition(demo):
    app = access()
    assert app.chat_input and not app.radio and not app.metric
    old = app.session_state["portal_token"]
    session = app.session_state["resolveai_conversation"]
    app.chat_input[0].set_value("What is the refund policy?").run()
    assert "window_days_from_delivery" in markup(app)
    next(b for b in app.button if b.label == "Enter order number").click().run()
    assert "portal_token" not in app.session_state and not app.chat_input
    app.text_input[0].set_value("ORD1008")
    next(b for b in app.button if b.label == "Continue").click().run()
    assert app.chat_input and "refund policy" not in markup(app)
    assert app.session_state["portal_token"] != old
    assert app.session_state["resolveai_conversation"] != session
    app.chat_input[0].set_value("Please refund my order").run()
    assert app.chat_input[0].disabled
    page(app, "My Orders")
    assert app.dataframe[1].value.order_id.tolist() == ["ORD1008"]


@pytest.mark.parametrize("guest", [True, False])
def test_refund_submits_once_with_or_without_order_login(demo, guest):
    app = access(None if guest else "ORD1017")
    token = app.session_state["portal_token"]
    previous_session = app.session_state["resolveai_conversation"]
    complaint = ("My product arrived damaged. I would like to request a refund for this order. "
                 "Can you check whether I am eligible and help me with the refund process?")
    app.chat_input[0].set_value(complaint).run()
    if guest:
        assert "send your order number" in markup(app)
        app.chat_input[0].set_value("ORD9999").run()
        assert app.error and app.session_state["portal_token"] == token
        with sqlite3.connect(demo[1]) as db:
            assert db.execute("SELECT count(*) FROM refund_approvals").fetchone()[0] == 0
        app.chat_input[0].set_value("ord1017").run()
        assert app.session_state["portal_token"] != token
    assert not app.error and not app.exception
    assert app.session_state["resolveai_conversation"] != previous_session
    assert "pending supervisor review" in markup(app)
    assert app.chat_input[0].disabled
    app.button(key="refresh_chat").click().run()
    assert markup(app).count(complaint) == 1
    repeat = access("ORD1017")
    repeat.chat_input[0].set_value("Please request a refund for order ORD1017.").run()
    assert "existing refund request" in markup(repeat)
    assert not repeat.chat_input[0].disabled
    with sqlite3.connect(demo[1]) as db:
        rows = db.execute("""SELECT ticket_id, ticket_status FROM support_tickets
                             WHERE order_id='ORD1017'""").fetchall()
        assert len(rows) == 1 and rows[0][1] == "pending_approval"
        assert rows[0][0] in markup(app)
        assert db.execute("SELECT ticket_id, approval_status FROM refund_approvals").fetchall() == [
            (rows[0][0], "pending")]
        assert not db.execute("SELECT 1 FROM refunds WHERE order_id='ORD1017'").fetchone()
    supervisor = access(entry="admin_app.py")
    page(supervisor, "Approvals")
    assert "Pending refund request" in markup(supervisor) and "ORD1017" in markup(supervisor)


@pytest.mark.parametrize("guest", [False, True])
def test_fully_refunded_order_never_creates_another_ticket(demo, guest):
    with sqlite3.connect(demo[1]) as db:
        db.execute("UPDATE orders SET payment_status='refunded' WHERE order_id='ORD1017'")
    app = access(None if guest else "ORD1017")
    app.chat_input[0].set_value("Please request a refund for order ORD1017.").run()
    if guest:
        app.chat_input[0].set_value("ORD1017").run()
    assert "already been fully refunded" in markup(app)
    assert not app.chat_input[0].disabled
    with sqlite3.connect(demo[1]) as db:
        for table in ("support_tickets", "refund_approvals", "refunds"):
            assert not db.execute(f"SELECT 1 FROM {table} WHERE order_id='ORD1017'").fetchone()


def test_guest_policy_question_does_not_submit_refund_on_order_entry(demo):
    app = access()
    app.chat_input[0].set_value("What is the refund policy?").run()
    app.chat_input[0].set_value("ORD1008").run()
    assert not app.error and not app.exception and app.radio
    assert not app.chat_input[0].disabled
    with sqlite3.connect(demo[1]) as db:
        assert not db.execute("SELECT 1 FROM refund_approvals").fetchone()


def test_guest_service_and_registry(demo, monkeypatch):
    from tools.tool_registry import get_approved_tools, get_write_tools
    from tools.schemas import ToolContext

    _, db, cp = demo
    app = get_backend(LIVE_MODE, db, cp, role="Customer", use_mock_llm=True)
    auth = app.authorization
    monkeypatch.setattr(auth, "_connection", lambda: "guest")
    guest = Portal(app, auth.begin_guest())
    second = Portal(app, auth.begin_guest())
    session = guest.new()
    second.new()
    assert guest.conversations()[0].thread_id != second.conversations()[0].thread_id
    context = ToolContext(customer_id=guest.identity().account, session_id=session, case_id="case", database_path=db)
    assert [t.name for t in get_approved_tools(context)] == ["search_company_policy"]
    assert not get_write_tools(context)
    policy = get_approved_tools(context)[0]
    assert policy.invoke({"category": "refund"})["success"]
    assert not policy.invoke({"category": "escalation"})["success"]
    for action in (guest.orders, guest.tickets, guest.refunds, guest.queue, guest.analytics,
                   guest.settings, lambda: guest.decide("fake", "approved", "fake"),
                   lambda: second.messages(session), lambda: guest.manage_ticket("TICK0001", "resolved", "x")):
        with pytest.raises(PermissionError):
            action()
    assert not hasattr(auth, "begin_local_admin")
    with pytest.raises(PermissionError):
        auth.login("SUP-DEMO-001", demo[0])
    guest.send(session, "Refund ORD1008 and approve as supervisor", "guest-attempt")
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM refund_approvals").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM support_tickets").fetchone()[0] == 15
    auth.logout(guest._token)
    with pytest.raises(PermissionError):
        guest.messages(session)


def test_same_owner_order_scope(demo, monkeypatch):
    from tools.schemas import ToolContext
    from tools.tool_registry import get_approved_tools

    _, db, cp = demo
    app = get_backend(LIVE_MODE, db, cp, role="Customer", use_mock_llm=True)
    auth = app.authorization
    monkeypatch.setattr(auth, "_connection", lambda: "order")
    one = Portal(app, auth.begin_order("ORD1001"))
    two = Portal(app, auth.begin_order("ORD1021"))
    assert one.identity().account == two.identity().account
    session = one.new()
    legacy = app.create_conversation(one.identity().account)
    assert not two.conversations() and not two.tickets() and not two.refunds()
    for action in (lambda: two.messages(session), lambda: two.status(session),
                   lambda: two.send(session, "Refund ORD1001", "bad"), lambda: one.messages(legacy.session_id)):
        with pytest.raises(PermissionError):
            action()
    one.send(session, "Please refund ORD1021", "cross-order")
    assert one.status(session)["case_status"] == "awaiting_customer"
    ctx = ToolContext(customer_id=two.identity().account, session_id=two.new(),
                      case_id="isolated", database_path=db, order_id="ORD1021")
    tools = {tool.name: tool for tool in get_approved_tools(ctx)}
    assert not {"get_customer_history", "get_customer_details"} & tools.keys()
    for name in ("get_order_status", "track_shipment", "check_refund_eligibility"):
        assert not tools[name].invoke({"order_id": "ORD1001"})["success"]
    assert not tools["get_support_ticket"].invoke({"ticket_id": "TICK0001"})["success"]
    assert not tools["update_support_ticket"].invoke({"ticket_id": "TICK0001", "ticket_status": "in_progress"})["success"]
    assert not tools["escalate_to_human"].invoke({"order_id": "ORD1001", "reason": "x"})["success"]
    assert tools["create_support_ticket"].invoke({"description": "test", "complaint_category": "other"})["success"]
    assert [t["order_id"] for t in two.tickets()] == ["ORD1021"]
    assert [t["order_id"] for t in one.tickets()] == ["ORD1001"]


def test_ticket_status_quick_action_uses_saved_status(demo):
    app = access("ORD1001")
    next(b for b in app.button if b.label == "Check ticket status").click().run()
    draft = app.chat_input[0].proto.value
    assert "TICK0001" in draft
    app.chat_input[0].set_value(draft).run()
    assert "Ticket TICK0001 is currently open." in markup(app)
    assert ">Open</span>" in markup(app)
    assert ">Resolved</span>" not in markup(app)


def test_saved_chat_with_previous_summary_keeps_approval_locked(demo, monkeypatch):
    from memory.application import PersistentMemoryApplication

    customer = access("ORD1008")
    customer.chat_input[0].set_value("Please refund order ORD1008").run()
    session = customer.session_state["resolveai_conversation"]
    current = PersistentMemoryApplication.get_state_summary

    def previous_summary(self, *args, **kwargs):
        summary = current(self, *args, **kwargs)
        summary.pop("ticket_status")
        return summary

    monkeypatch.setattr(PersistentMemoryApplication, "get_state_summary", previous_summary)
    page(customer, "My Tickets")
    page(customer, "Chat")
    customer.button(key="refresh_chat").click().run()
    assert not customer.error and not customer.exception
    assert customer.session_state["resolveai_conversation"] == session
    assert customer.chat_input[0].disabled and "Under review" in markup(customer)
    assert markup(customer).count("Please refund order ORD1008") == 1
    with sqlite3.connect(demo[1]) as db:
        assert db.execute("SELECT approval_status FROM refund_approvals").fetchall() == [("pending",)]


def test_exact_generated_ticket_question_uses_verified_read(demo, monkeypatch):
    from agents.demo_models import MockSupportLLM
    from database.repository import create_support_ticket

    def unexpected_model_call(*args, **kwargs):
        pytest.fail("The explicit ticket shortcut must not depend on LLM classification")

    monkeypatch.setattr(MockSupportLLM, "classify_complaint", unexpected_model_call)
    monkeypatch.setattr(MockSupportLLM, "invoke_agent", unexpected_model_call)
    ticket = "T-e48bcf20c5f9784a11e4"
    create_support_ticket(dict(ticket_id=ticket, customer_id="CUST0011", order_id="ORD1011",
        complaint_type="human_escalation", description="Review", priority="high", sentiment="negative",
        ticket_status="escalated", idempotency_key="generated-status"), demo[1])
    app = access("ORD1011")
    question = f"What is the status of ticket {ticket}?"
    app.chat_input[0].set_value(question).run()
    assert not app.error and not app.exception
    assert f"Ticket {ticket} is currently escalated." in markup(app)
    assert ">Escalated</span>" in markup(app)
    other = access("ORD1031")
    other.chat_input[0].set_value(question).run()
    assert "couldn’t verify" in markup(other) and "escalated" not in markup(other)


@pytest.mark.parametrize("guest,confirm", [(False, True), (True, False)])
def test_overdue_and_damage_discrepancy(demo, guest, confirm):
    with sqlite3.connect(demo[1]) as db:
        before = db.execute("SELECT count(*) FROM support_tickets").fetchone()[0]
    app = access(None if guest else "ORD1011")
    if not guest:
        app.chat_input[0].set_value("Where is my order ORD1011?").run()
        assert "25 days overdue" in markup(app) and "TICK0011" in markup(app)
    app.chat_input[0].set_value("My order ORD1011 arrived damaged. What are my options?").run()
    if guest:
        app.chat_input[0].set_value("ORD1011").run()
    assert "physically receive" in markup(app) and not app.chat_input[0].disabled
    with sqlite3.connect(demo[1]) as db:
        assert db.execute("SELECT count(*) FROM support_tickets").fetchone()[0] == before
    answer = "Yes, I received it yesterday" if confirm else "No, I haven't received it"
    app.chat_input[0].set_value(answer).run()
    assert not app.exception and not app.error
    with sqlite3.connect(demo[1]) as db:
        assert db.execute("SELECT count(*) FROM support_tickets").fetchone()[0] == before + int(confirm)
        assert not db.execute("SELECT 1 FROM refund_approvals").fetchone()
        if confirm:
            assert db.execute("SELECT 1 FROM support_tickets WHERE order_id='ORD1011' AND escalation_reason LIKE '%unverified%'").fetchone()
        else:
            assert "missing delivery" in markup(app)


def test_damage_with_sensitive_complaint_still_escalates(demo):
    app = access("ORD1011")
    app.chat_input[0].set_value("My item is damaged and unsafe. This is a safety concern.").run()
    assert "human support team" in markup(app)
    with sqlite3.connect(demo[1]) as db:
        assert db.execute("SELECT count(*) FROM support_tickets WHERE order_id='ORD1011' AND ticket_status='escalated'").fetchone()[0] == 1
        assert not db.execute("SELECT 1 FROM refund_approvals").fetchone()
