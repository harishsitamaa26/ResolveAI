"""Environment-backed settings for the ResolveAI LLM integration."""

from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=False)


def _positive_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value < 1:
        raise ValueError(f"{name} must be greater than zero")
    return value


def _nonnegative_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value < 0:
        raise ValueError(f"{name} must not be negative")
    return value


def _boolean(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean value")


def _positive_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


@dataclass(frozen=True)
class Settings:
    openrouter_api_key: str = field(repr=False)
    openrouter_base_url: str
    primary_model: str
    fallback_model: Optional[str]
    temperature: float = 0.0
    timeout_seconds: int = 60
    max_retries: int = 2
    database_path: str = "database/resolveai.db"
    database_timeout_seconds: int = 10
    checkpoint_path: str = "memory/checkpoints.db"
    memory_enabled: bool = True
    max_conversation_messages: int = 40
    checkpoint_timeout_seconds: int = 30
    max_tool_retries: int = 2
    retry_initial_delay_seconds: float = 1.0
    retry_max_delay_seconds: float = 8.0
    max_agent_steps: int = 20
    max_tool_executions: int = 15
    max_model_fallbacks: int = 1
    max_model_attempts: int = 9
    workflow_deadline_seconds: int = 120
    max_output_corrections: int = 1
    supervisor_ids: tuple[str, ...] = ("SUP-DEMO-001",)

    langfuse_enabled: bool = False
    langfuse_public_key: str = field(default="", repr=False)
    langfuse_secret_key: str = field(default="", repr=False)
    langfuse_base_url: str = ""
    langfuse_tracing_environment: str = "development"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            langfuse_enabled=os.getenv("LANGFUSE_ENABLED", "").strip().lower() in {"true", "1", "yes", "on"},
            langfuse_public_key=os.getenv("LANGFUSE_PUBLIC_KEY", "").strip(),
            langfuse_secret_key=os.getenv("LANGFUSE_SECRET_KEY", "").strip(),
            langfuse_base_url=(os.getenv("LANGFUSE_BASE_URL") or os.getenv("LANGFUSE_HOST", "")).strip().rstrip("/"),
            langfuse_tracing_environment=os.getenv("LANGFUSE_TRACING_ENVIRONMENT", "development").strip(),
            openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
            openrouter_base_url=os.getenv(
                "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
            ).strip().rstrip("/"),
            primary_model=os.getenv("PRIMARY_MODEL", "mistralai/mistral-small-3.2-24b-instruct").strip(),
            fallback_model=(os.getenv("FALLBACK_MODEL", "").strip() or None),
            temperature=float(os.getenv("LLM_TEMPERATURE", "0")),
            timeout_seconds=_positive_int("LLM_TIMEOUT_SECONDS", 60),
            max_retries=_nonnegative_int("LLM_MAX_RETRIES", 2),
            database_path=os.getenv("DATABASE_PATH", "database/resolveai.db").strip(),
            database_timeout_seconds=_positive_int("DATABASE_TIMEOUT_SECONDS", 10),
            checkpoint_path=os.getenv("CHECKPOINT_PATH", "memory/checkpoints.db").strip(),
            memory_enabled=_boolean("MEMORY_ENABLED", True),
            max_conversation_messages=_positive_int("MAX_CONVERSATION_MESSAGES", 40),
            checkpoint_timeout_seconds=_positive_int("CHECKPOINT_TIMEOUT_SECONDS", 30),
            max_tool_retries=_nonnegative_int("MAX_TOOL_RETRIES", 2),
            retry_initial_delay_seconds=_positive_float("RETRY_INITIAL_DELAY", 1.0),
            retry_max_delay_seconds=_positive_float("RETRY_MAX_DELAY", 8.0),
            max_agent_steps=_positive_int("MAX_AGENT_STEPS", 20),
            max_tool_executions=_positive_int("MAX_TOOL_EXECUTIONS", 15),
            max_model_fallbacks=_nonnegative_int("MAX_MODEL_FALLBACKS", 1),
            max_model_attempts=_positive_int("MAX_MODEL_ATTEMPTS", 9),
            workflow_deadline_seconds=_positive_int("WORKFLOW_DEADLINE_SECONDS", 120),
            max_output_corrections=_nonnegative_int("MAX_OUTPUT_CORRECTIONS", 1),
            supervisor_ids=tuple(item.strip() for item in os.getenv("SUPERVISOR_IDS", "SUP-DEMO-001").split(",") if item.strip()),
        )

    def validate(self) -> "Settings":
        if not self.openrouter_api_key:
            raise ValueError("OPENROUTER_API_KEY is required")
        if not self.openrouter_base_url:
            raise ValueError("OPENROUTER_BASE_URL is required")
        if not self.primary_model:
            raise ValueError("PRIMARY_MODEL is required")
        if not self.checkpoint_path:
            raise ValueError("CHECKPOINT_PATH must not be empty")
        if self.max_conversation_messages < 16:
            raise ValueError("MAX_CONVERSATION_MESSAGES must be at least 16")
        if self.max_model_fallbacks < 0 or self.max_model_fallbacks > 1:
            raise ValueError("MAX_MODEL_FALLBACKS must be 0 or 1")
        if self.retry_max_delay_seconds < self.retry_initial_delay_seconds:
            raise ValueError("RETRY_MAX_DELAY must be greater than or equal to RETRY_INITIAL_DELAY")
        if self.max_model_attempts < self.max_retries + 1:
            raise ValueError("MAX_MODEL_ATTEMPTS must allow at least one configured primary-model attempt")
        return self


settings = Settings.from_env()
