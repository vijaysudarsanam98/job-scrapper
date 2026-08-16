from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


class JobSource(StrEnum):
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    SMARTRECRUITERS = "smartrecruiters"
    GOOGLE_JOBS = "google_jobs"
    NAUKRI = "naukri"
    INDEED = "indeed"
    LINKEDIN_IMPORT = "linkedin_import"
    WELLFOUND = "wellfound"
    YC_JOBS = "yc_jobs"
    INSTAHYRE = "instahyre"
    CUTSHORT = "cutshort"
    HIRIST = "hirist"
    COMPANY_SITE = "company_site"


class WorkplaceType(StrEnum):
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"


class JobSourceReference(BaseModel):
    """One place where a normalized job was discovered."""

    model_config = ConfigDict(extra="forbid")

    source: JobSource
    external_id: str
    job_url: HttpUrl
    apply_url: HttpUrl


class NormalizedJob(BaseModel):
    """Source-neutral job contract used by every collector and downstream service."""

    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=500)
    company: str = Field(min_length=1, max_length=500)
    location: str = Field(default="", max_length=1000)
    remote: bool = False
    workplace_type: WorkplaceType = WorkplaceType.UNKNOWN
    description: str = ""
    job_url: HttpUrl
    apply_url: HttpUrl
    source: JobSource
    ats: str = Field(default="", max_length=100)
    posted_at: datetime | None = None
    source_updated_at: datetime | None = None
    scraped_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    salary_min: int | None = Field(default=None, ge=0)
    salary_max: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    source_metadata: dict[str, Any] = Field(default_factory=dict)
    source_references: list[JobSourceReference] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_salary_range(self) -> "NormalizedJob":
        if (
            self.salary_min is not None
            and self.salary_max is not None
            and self.salary_min > self.salary_max
        ):
            raise ValueError("salary_min cannot be greater than salary_max")
        if self.currency:
            self.currency = self.currency.upper()
        if not self.source_references:
            self.source_references.append(
                JobSourceReference(
                    source=self.source,
                    external_id=self.external_id,
                    job_url=self.job_url,
                    apply_url=self.apply_url,
                )
            )
        return self

    @property
    def canonical_key(self) -> str:
        """Stable within-run identity; durable cross-source deduplication comes later."""
        return f"{self.source}:{self.external_id}"
