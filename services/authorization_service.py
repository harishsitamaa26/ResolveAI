"""Configured fictional supervisor identity for the isolated demo CLI."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from config.settings import Settings, settings


class SupervisorContext(BaseModel):
    """Application-issued identity; a role string from a customer is never accepted."""
    model_config = ConfigDict(frozen=True)
    supervisor_id: str = Field(min_length=3, max_length=64)
    issuer: Literal["configured_supervisor_cli"]


class AuthorizationService:
    def __init__(self, configuration: Settings = settings):
        self._allowed = frozenset(configuration.supervisor_ids)
        self._issued_contexts = {}

    def authenticate_supervisor_cli(self, configured_id: str) -> SupervisorContext:
        candidate = configured_id.strip() if isinstance(configured_id, str) else ""
        if not candidate or candidate not in self._allowed:
            raise PermissionError("Supervisor identity is not configured for this demo")
        context = SupervisorContext(supervisor_id=candidate, issuer="configured_supervisor_cli")
        self._issued_contexts[id(context)] = context
        return context

    def require_supervisor(self, context: object) -> SupervisorContext:
        if (not isinstance(context, SupervisorContext) or context.issuer != "configured_supervisor_cli"
                or self._issued_contexts.get(id(context)) is not context):
            raise PermissionError("A trusted supervisor CLI context is required")
        if context.supervisor_id not in self._allowed:
            raise PermissionError("Supervisor identity is no longer authorized")
        return context
