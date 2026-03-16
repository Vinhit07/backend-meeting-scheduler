from __future__ import annotations

from enum import Enum
from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppEnv(str, Enum):
    development = "development"
    testing = "testing"
    production = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Application ──────────────────────────────────────────────────
    app_env: AppEnv = AppEnv.development
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_debug: bool = False
    frontend_origin: str = "http://localhost:5173"

    # ── Database ──────────────────────────────────────────────────────
    database_url: str = Field(..., description="Async PostgreSQL DSN")
    database_url_sync: str = Field(..., description="Sync PostgreSQL DSN (for Alembic)")

    # ── Redis ─────────────────────────────────────────────────────────
    redis_url: str = "redis://localhost:6379/0"

    # ── JWT ───────────────────────────────────────────────────────────
    jwt_secret_key: str = Field(..., min_length=32)
    jwt_algorithm: Literal["HS256", "RS256"] = "HS256"
    jwt_access_token_expire_minutes: int = 30
    jwt_refresh_token_expire_days: int = 7

    # ── Azure AD ──────────────────────────────────────────────────────
    azure_tenant_id: str = ""
    azure_client_id: str = ""
    azure_client_secret: str = ""
    azure_redirect_uri: str = "http://localhost:8000/api/v1/auth/sso/callback"

    # ── Microsoft Graph ───────────────────────────────────────────────
    graph_client_id: str = ""
    graph_client_secret: str = ""
    graph_tenant_id: str = ""
    graph_calendar_from_email: str = ""

    # ── Groq AI ───────────────────────────────────────────────────────
    groq_api_key: str = ""
    groq_model: str = "llama3-70b-8192"

    # ── Celery ────────────────────────────────────────────────────────
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"

    # ── OpenSearch ────────────────────────────────────────────────────
    opensearch_enabled: bool = False
    opensearch_url: str = "http://localhost:9200"
    opensearch_username: str = "admin"
    opensearch_password: str = "admin"

    # ── Encryption ────────────────────────────────────────────────────
    fernet_key: str = ""

    # ── File Storage ──────────────────────────────────────────────────
    floor_plan_upload_dir: str = "/app/uploads/floor-plans"

    # ── Webhook ───────────────────────────────────────────────────────
    webhook_signing_secret: str = ""

    # ── Rate limiting ─────────────────────────────────────────────────
    rate_limit_default: int = 100       # per minute
    rate_limit_auth: int = 10           # per minute
    rate_limit_webhooks: int = 1000     # per minute

    @property
    def is_production(self) -> bool:
        return self.app_env == AppEnv.production

    @property
    def is_development(self) -> bool:
        return self.app_env == AppEnv.development


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
