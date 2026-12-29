"""Only the local operations process can issue demo supervisor sessions."""
import os

import streamlit as st

from services.portal import PortalAuthorization


class LocalAdminAuthorization(PortalAuthorization):
    def _check_local(self):
        account = os.getenv("SUPERVISOR_UI_ID", "SUP-DEMO-001")
        if (self._role != "Supervisor" or os.getenv("RESOLVEAI_LOCAL_DEMO_ADMIN") != "1"
                or st.get_option("server.address") != "127.0.0.1" or account not in self._allowed):
            raise PermissionError
        return account

    def begin_local_admin(self):
        return self._issue(self._check_local())

    def verify(self, token, role=None):
        account = self._check_local()
        identity = super().verify(token, role)
        if identity.account != account:
            raise PermissionError
        return identity
