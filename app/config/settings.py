from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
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
    lever_sites: str = ""
    ashby_boards: str = ""
    smartrecruiters_companies: str = ""
    serpapi_api_key: SecretStr = SecretStr("")
    google_jobs_api_provider: str = "serpapi"
    serpapi_search_queries: str = (
        "AI software engineer Bangalore;LLM GenAI agent engineer Bangalore;"
        "AI software engineer remote India"
    )
    serpapi_location: str = "Bengaluru, Karnataka, India"
    serpapi_country: str = "in"
    serpapi_pages_per_query: int = Field(default=2, ge=1, le=10)
    greenhouse_max_concurrency: int = Field(default=3, ge=1, le=20)
    source_max_concurrency: int = Field(default=4, ge=1, le=20)
    http_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    http_max_attempts: int = Field(default=3, ge=1, le=8)

    enabled_sources: str = "greenhouse"
    search_keywords: str = ""
    search_locations: str = ""
    ai_jd_keywords: str = (
        "LangChain,LangGraph,LlamaIndex,chatbot,AI agent,agentic AI,Claude API,Claude model,"
        "Claude Code,Claude integration,Claude agent,OpenAI API,Azure OpenAI,ChatGPT,GPT,LLM,"
        "large language model,RAG,retrieval augmented generation,MCP,model context protocol,"
        "vector database,vector store,embedding,prompt engineering,fine tuning"
    )
    notification_locations: str = "Bengaluru,Bangalore,Remote"

    naukri_feed_url: str = ""
    naukri_feed_token: SecretStr = SecretStr("")
    naukri_import_path: Path | None = None
    indeed_feed_url: str = ""
    indeed_feed_token: SecretStr = SecretStr("")
    indeed_import_path: Path | None = None
    linkedin_import_path: Path | None = None
    wellfound_import_path: Path | None = None
    yc_jobs_import_path: Path | None = None
    instahyre_import_path: Path | None = None
    cutshort_import_path: Path | None = None
    hirist_import_path: Path | None = None
    import_max_file_size_mb: int = Field(default=25, ge=1, le=250)
    linkedin_max_file_size_mb: int = Field(default=25, ge=1, le=250)
    people_research_path: Path | None = None
    people_research_max_file_size_mb: int = Field(default=5, ge=1, le=25)
    people_research_max_jobs: int = Field(default=50, ge=1, le=500)

    resume_path: Path | None = None
    resume_min_score: int = Field(default=0, ge=0, le=100)

    apollo_api_key: SecretStr = SecretStr("")
    apollo_export_path: Path | None = None
    apollo_auto_research: bool = True
    apollo_max_companies: int = Field(default=25, ge=1, le=100)
    apollo_max_concurrency: int = Field(default=4, ge=1, le=10)
    apollo_recruiter_titles: str = (
        "recruiter,technical recruiter,talent acquisition,talent acquisition partner,"
        "head of talent,recruiting manager"
    )
    apollo_leader_titles: str = (
        "engineering manager,head of engineering,director of engineering,vp of engineering,"
        "machine learning manager,head of ai"
    )
    apollo_person_locations: str = ""

    google_people_search_enabled: bool = False
    google_people_max_companies: int = Field(default=6, ge=1, le=50)
    google_people_cache_path: Path | None = None

    gemini_api_key: SecretStr = SecretStr("")
    resume_tailor_enabled: bool = False
    resume_tailor_model: str = "gemini-3.7-flash"
    resume_tailor_max_jobs: int = Field(default=5, ge=1, le=50)
    resume_tailor_concurrency: int = Field(default=2, ge=1, le=8)
    resume_tailor_output_dir: Path = Path("./tailored-resumes")

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key.get_secret_value().strip())

    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    email_from: str = ""
    email_recipients: str = ""
    notification_min_jobs: int = Field(default=20, ge=0, le=50)
    notification_max_jobs: int = Field(default=0, ge=0, le=1000)
    notification_max_age_days: int = Field(default=7, ge=1, le=30)

    scheduler_enabled: bool = False
    schedule_hour: int = Field(default=8, ge=0, le=23)
    schedule_minute: int = Field(default=0, ge=0, le=59)
    schedule_timezone: str = "Asia/Kolkata"

    @field_validator(
        "naukri_import_path",
        "indeed_import_path",
        "linkedin_import_path",
        "wellfound_import_path",
        "yc_jobs_import_path",
        "instahyre_import_path",
        "cutshort_import_path",
        "hirist_import_path",
        "people_research_path",
        "resume_path",
        "apollo_export_path",
        "google_people_cache_path",
        mode="before",
    )
    @classmethod
    def blank_path_is_unset(cls, value: object) -> object:
        """Treat `SETTING=` in a .env file as unset, not as the current directory."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_smtp_transport(self) -> "Settings":
        if self.smtp_use_tls and self.smtp_use_ssl:
            raise ValueError("SMTP_USE_TLS and SMTP_USE_SSL cannot both be enabled")
        if self.notification_max_jobs and self.notification_min_jobs > self.notification_max_jobs:
            raise ValueError("NOTIFICATION_MIN_JOBS cannot exceed NOTIFICATION_MAX_JOBS")
        return self

    @property
    def board_tokens(self) -> list[str]:
        return _split_csv(self.greenhouse_board_tokens)

    @property
    def lever_site_names(self) -> list[str]:
        return _split_csv(self.lever_sites)

    @property
    def ashby_board_names(self) -> list[str]:
        return _split_csv(self.ashby_boards)

    @property
    def smartrecruiters_company_names(self) -> list[str]:
        return _split_csv(self.smartrecruiters_companies)

    @property
    def serpapi_queries(self) -> list[str]:
        return list(
            dict.fromkeys(
                query.strip() for query in self.serpapi_search_queries.split(";") if query.strip()
            )
        )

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
    def jd_keywords(self) -> list[str]:
        return _split_csv(self.ai_jd_keywords)

    @property
    def allowed_notification_locations(self) -> list[str]:
        return _split_csv(self.notification_locations)

    @property
    def configured_sources(self) -> set[JobSource]:
        aliases = {
            "greenhouse": JobSource.GREENHOUSE,
            "lever": JobSource.LEVER,
            "ashby": JobSource.ASHBY,
            "smartrecruiters": JobSource.SMARTRECRUITERS,
            "serpapi": JobSource.GOOGLE_JOBS,
            "google_jobs": JobSource.GOOGLE_JOBS,
            "naukri": JobSource.NAUKRI,
            "indeed": JobSource.INDEED,
            "linkedin": JobSource.LINKEDIN_IMPORT,
            "linkedin_import": JobSource.LINKEDIN_IMPORT,
            "wellfound": JobSource.WELLFOUND,
            "yc": JobSource.YC_JOBS,
            "yc_jobs": JobSource.YC_JOBS,
            "instahyre": JobSource.INSTAHYRE,
            "cutshort": JobSource.CUTSHORT,
            "hirist": JobSource.HIRIST,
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

    @property
    def apollo_configured(self) -> bool:
        return bool(self.apollo_api_key.get_secret_value().strip())

    @property
    def apollo_recruiter_title_list(self) -> list[str]:
        return _split_csv(self.apollo_recruiter_titles)

    @property
    def apollo_leader_title_list(self) -> list[str]:
        return _split_csv(self.apollo_leader_titles)

    @property
    def apollo_person_location_list(self) -> list[str]:
        return _split_csv(self.apollo_person_locations)


def _split_csv(value: str) -> list[str]:
    """Split a comma-separated setting while preserving order and removing duplicates."""
    return list(dict.fromkeys(item.strip() for item in value.split(",") if item.strip()))


@lru_cache
def get_settings() -> Settings:
    return Settings()
