from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or a local `.env` file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "development"
    log_level: str = "INFO"
    api_key: str = ""

    greenhouse_board_tokens: str = ""
    greenhouse_max_concurrency: int = Field(default=3, ge=1, le=20)
    http_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    http_max_attempts: int = Field(default=3, ge=1, le=8)

    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    email_from: str = ""
    email_recipients: str = ""

    scheduler_enabled: bool = False
    schedule_hour: int = Field(default=8, ge=0, le=23)
    schedule_minute: int = Field(default=0, ge=0, le=59)
    schedule_timezone: str = "Asia/Kolkata"

    @model_validator(mode="after")
    def validate_smtp_transport(self) -> "Settings":
        if self.smtp_use_tls and self.smtp_use_ssl:
            raise ValueError("SMTP_USE_TLS and SMTP_USE_SSL cannot both be enabled")
        return self

    @property
    def board_tokens(self) -> list[str]:
        return _split_csv(self.greenhouse_board_tokens)

    @property
    def recipients(self) -> list[str]:
        return _split_csv(self.email_recipients)

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.email_from and self.recipients)


def _split_csv(value: str) -> list[str]:
    """Split a comma-separated setting while preserving order and removing duplicates."""
    return list(dict.fromkeys(item.strip() for item in value.split(",") if item.strip()))


@lru_cache
def get_settings() -> Settings:
    return Settings()
