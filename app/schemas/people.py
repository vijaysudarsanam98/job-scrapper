from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from app.schemas.job import JobSource


class ContactType(StrEnum):
    RECRUITER = "recruiter"
    ENGINEERING_LEADER = "engineering_leader"
    TEAM_MEMBER = "team_member"


class ResearchConfidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class PotentialContact(BaseModel):
    """A sourced professional contact and an unsent outreach draft."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=300)
    organization: str = Field(min_length=1, max_length=300)
    contact_type: ContactType
    linkedin_url: HttpUrl
    location: str = Field(default="", max_length=300)
    why_relevant: str = Field(min_length=1, max_length=1000)
    research_summary: str = Field(min_length=1, max_length=1500)
    evidence_urls: list[HttpUrl] = Field(default_factory=list, max_length=5)
    confidence: ResearchConfidence = ResearchConfidence.MEDIUM
    message_draft: str = Field(min_length=1, max_length=2000)
    provider: str = Field(default="apollo", max_length=50)


class JobPeopleResearch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_url: HttpUrl
    company: str = Field(min_length=1, max_length=500)
    job_title: str = Field(min_length=1, max_length=500)
    source: JobSource | None = None
    external_id: str | None = Field(default=None, max_length=255)
    contacts: list[PotentialContact] = Field(default_factory=list, max_length=2)


class PeopleResearchEnvelope(BaseModel):
    """Stateless handoff produced by an Apollo-enabled Codex enrichment run."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=1, ge=1, le=1)
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    jobs: list[JobPeopleResearch] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def reject_duplicate_jobs(self) -> "PeopleResearchEnvelope":
        seen: set[str] = set()
        for job in self.jobs:
            key = str(job.job_url).rstrip("/").casefold()
            if key in seen:
                raise ValueError(f"duplicate people research job URL: {job.job_url}")
            seen.add(key)
        return self
