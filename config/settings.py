"""
Centralised settings — loaded once at startup via pydantic-settings.
All values come from environment variables or the .env file.
"""
from functools import lru_cache
from typing import Literal

import structlog
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

log = structlog.get_logger(__name__)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── LLM ──
    gemini_api_key: str = ""
    groq_api_key: str = ""
    llm_provider: Literal["gemini", "groq"] = "gemini"
    gemini_model: str = "gemini-1.5-flash"
    groq_model: str = "llama-3.1-8b-instant"
    llm_fallback_provider: Literal["gemini", "groq"] = "groq"

    # ── Embeddings ──
    embedding_model: str = "all-MiniLM-L6-v2"
    embedding_device: str = "cpu"

    # ── Vector Store ──
    chroma_host: str = "localhost"
    chroma_port: int = 8000
    chroma_collection: str = "support_knowledge_base"

    # ── Database ──
    database_url: str = "sqlite+aiosqlite:///./data/support_ops.db"

    # ── Redis ──
    redis_url: str = "redis://localhost:6379/0"
    redis_ttl_seconds: int = 3600

    # ── API ──
    api_host: str = "0.0.0.0"
    api_port: int = 8080
    api_secret_key: str = Field(default="dev-secret-change-in-prod")
    allowed_origins: str = "http://localhost:8501"

    # ── Langfuse ──
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    # ── Gmail ──
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_redirect_uri: str = "http://localhost:8080/auth/gmail/callback"
    gmail_token_file: str = "./config/gmail_token.json"

    # ── Slack ──
    slack_bot_token: str = ""
    slack_signing_secret: str = ""
    slack_support_channel: str = "#support"

    # ── Human Approval ──
    human_approval_email: str = ""
    human_approval_slack_channel: str = "#support-escalations"
    auto_approve_delay_seconds: int = 0

    # ── Business Config ──
    company_name: str = "Acme Corp"
    company_sla_hours_low: int = 72
    company_sla_hours_medium: int = 24
    company_sla_hours_high: int = 4
    company_sla_hours_critical: int = 1

    # ── Logging ──
    log_level: str = "INFO"
    log_format: Literal["json", "pretty"] = "pretty"

    @model_validator(mode="after")
    def validate_llm_keys(self) -> "Settings":
        # Warn instead of raising so the app still boots and degrades
        # gracefully (agents fall back to human_review) without API keys.
        if self.llm_provider == "gemini" and not self.gemini_api_key:
            log.warning("gemini_api_key_missing_llm_calls_will_fail")
        if self.llm_provider == "groq" and not self.groq_api_key:
            log.warning("groq_api_key_missing_llm_calls_will_fail")
        return self

    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",")]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
