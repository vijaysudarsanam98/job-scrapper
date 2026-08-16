from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.job import NormalizedJob
from app.schemas.people import PotentialContact


class JobDescriptionProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str = ""
    seniority: str = ""
    required_experience: str = ""
    required_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    domain: list[str] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    location_requirements: list[str] = Field(default_factory=list)
    important_requirements: list[str] = Field(default_factory=list)


class MatchConfidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class MatchResult(BaseModel):
    """A ranking signal only. No score in this model authorizes job exclusion."""

    model_config = ConfigDict(extra="forbid")

    overall_score: int = Field(ge=0, le=100)
    technical_score: int = Field(ge=0, le=100)
    experience_score: int = Field(ge=0, le=100)
    domain_score: int = Field(ge=0, le=100)
    location_score: int = Field(ge=0, le=100)
    strengths: list[str] = Field(default_factory=list)
    partial_matches: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    reason: str = ""
    confidence: MatchConfidence = MatchConfidence.MEDIUM


class RankedJob(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job: NormalizedJob
    match: MatchResult | None = None
    people: list[PotentialContact] = Field(default_factory=list, max_length=2)
