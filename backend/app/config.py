"""Application configuration loaded from environment variables."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime settings with secret masking."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)
    static_dir: str = ""

    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://anomalydesk:anomalydesk_dev@127.0.0.1:5432/anomalydesk"
    )
    db_pool_size: int = Field(default=5, ge=1, le=20)
    db_max_overflow: int = Field(default=5, ge=0, le=20)

    llm_provider: Literal["deepseek", "openrouter", "ollama", "disabled"] = "disabled"
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    llm_api_key: SecretStr = SecretStr("")
    llm_daily_budget_usd: Decimal = Field(default=Decimal("0.50"), ge=Decimal("0.00"))
    llm_ip_hourly_limit: int = Field(default=5, ge=1, le=1000)
    llm_timeout_seconds: int = Field(default=20, ge=3, le=120)

    telegram_bot_token: SecretStr = SecretStr("")
    telegram_bot_username: str = ""
    telegram_webhook_secret: SecretStr = SecretStr("")

    webhook_hmac_secret: SecretStr = SecretStr("dev-only-webhook-secret")
    webhook_allowed_hosts: str = ""

    worker_poll_interval_seconds: float = Field(default=1.0, ge=0.05, le=60.0)
    worker_lease_seconds: int = Field(default=60, ge=5, le=600)
    worker_gc_interval_seconds: int = Field(default=60, ge=5, le=3600)
    worker_cb_failure_threshold: int = Field(default=3, ge=1, le=50)
    worker_cb_recovery_seconds: int = Field(default=30, ge=1, le=3600)

    sse_max_connections: int = Field(default=50, ge=1, le=500)
    sse_max_per_sandbox: int = Field(default=3, ge=1, le=20)

    sandbox_ttl_minutes: int = Field(default=60, ge=5, le=240)
    sandbox_max_per_ip: int = Field(default=3, ge=1, le=25)
    sandbox_max_active: int = Field(default=25, ge=1, le=100)
    sandbox_max_csv_bytes: int = Field(default=2_097_152, ge=1024, le=10_485_760)
    sandbox_max_csv_rows: int = Field(default=10_000, ge=10, le=100_000)

    @model_validator(mode="after")
    def _validate_production_secrets(self) -> Settings:
        """Fail closed when critical HMAC secret is unset or uses the dev default in production."""
        if self.app_env == "production":
            hmac_secret = self.webhook_hmac_secret.get_secret_value().strip()
            if not hmac_secret or hmac_secret == "dev-only-webhook-secret":
                raise ValueError(
                    "WEBHOOK_HMAC_SECRET must be set to a non-default secret in production."
                )
        return self

    @property
    def allowed_webhook_host_list(self) -> tuple[str, ...]:
        """Return normalized allowlist of self-hosted webhook destination hosts."""
        if not self.webhook_allowed_hosts.strip():
            return ()
        return tuple(
            host.strip().lower() for host in self.webhook_allowed_hosts.split(",") if host.strip()
        )
