import pytest
from memory.session_manager import SessionManager


def test_customer_owned_sessions_and_case_rotation(tmp_path):
    path = tmp_path / "checkpoint.db"
    with SessionManager(str(path)) as sessions:
        first = sessions.create_session("CUST0001")
        second = sessions.create_session("CUST0001")
        assert first.session_id != second.session_id
        assert first.thread_id != second.thread_id
        assert first.case_id != second.case_id
        assert sessions.get_session(first.session_id, "CUST0001").thread_id == first.thread_id
        assert len(sessions.list_sessions("CUST0001")) == 2
        with pytest.raises(PermissionError):
            sessions.get_session(first.session_id, "CUST0002")
        with pytest.raises(PermissionError):
            sessions.get_by_thread(first.thread_id, "CUST0002")
        updated = sessions.update_status(first.session_id, "CUST0001", "awaiting_customer")
        assert updated.status == "awaiting_customer"
        rotated = sessions.start_new_case(first.session_id, "CUST0001")
        assert rotated.thread_id == first.thread_id
        assert rotated.case_id != first.case_id
        assert rotated.status == "active"
