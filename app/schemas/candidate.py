from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class WorkExperience(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: str = ""
    title: str = ""
    start_date: date | None = None
    end_date: date | None = None
    summary: str = ""
    skills: list[str] = Field(default_factory=list)


class CandidateProfile(BaseModel):
    """Compact, reusable resume representation; raw resume text is not required per match."""

    model_config = ConfigDict(extra="forbid")

    years_experience: float | None = Field(default=None, ge=0)
    target_roles: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)
    work_experience: list[WorkExperience] = Field(default_factory=list)
    preferred_locations: list[str] = Field(default_factory=list)
    preferences: dict[str, Any] = Field(default_factory=dict)
