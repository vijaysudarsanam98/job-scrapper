from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.schemas.job import JobSource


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
    source_max_concurrency: int = Field(default=4, ge=1, le=20)
    http_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    http_max_attempts: int = Field(default=3, ge=1, le=8)

    enabled_sources: str = "greenhouse"
    search_keywords: str = ""
    search_locations: str = ""

    naukri_feed_url: str = ""
    naukri_feed_token: SecretStr = SecretStr("")
    naukri_import_path: Path | None = None
    indeed_feed_url: str = ""
    indeed_feed_token: SecretStr = SecretStr("")
    indeed_import_path: Path | None = None
    linkedin_import_path: Path | None = None
    import_max_file_size_mb: int = Field(default=25, ge=1, le=250)
    linkedin_max_file_size_mb: int = Field(default=25, ge=1, le=250)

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
    def keywords(self) -> list[str]:
        return _split_csv(self.search_keywords)

    @property
    def locations(self) -> list[str]:
        return _split_csv(self.search_locations)

    @property
    def configured_sources(self) -> set[JobSource]:
        aliases = {
            "greenhouse": JobSource.GREENHOUSE,
            "naukri": JobSource.NAUKRI,
            "indeed": JobSource.INDEED,
            "linkedin": JobSource.LINKEDIN_IMPORT,
            "linkedin_import": JobSource.LINKEDIN_IMPORT,
        }
        configured: set[JobSource] = set()
        unknown: list[str] = []
        for name in _split_csv(self.enabled_sources.casefold()):
            source = aliases.get(name)
            if source is None:
                unknown.append(name)
            else:
                configured.add(source)
        if unknown:
            raise ValueError(f"Unknown ENABLED_SOURCES values: {', '.join(unknown)}")
        return configured

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.email_from and self.recipients)


def _split_csv(value: str) -> list[str]:
    """Split a comma-separated setting while preserving order and removing duplicates."""
    return list(dict.fromkeys(item.strip() for item in value.split(",") if item.strip()))


@lru_cache
def get_settings() -> Settings:
    return Settings()
