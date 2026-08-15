from app.schemas.candidate import CandidateProfile, WorkExperience
from app.schemas.job import JobSource, NormalizedJob, WorkplaceType
from app.schemas.matching import (
    JobDescriptionProfile,
    MatchConfidence,
    MatchResult,
    RankedJob,
)

__all__ = [
    "CandidateProfile",
    "JobDescriptionProfile",
    "JobSource",
    "MatchConfidence",
    "MatchResult",
    "NormalizedJob",
    "RankedJob",
    "WorkExperience",
    "WorkplaceType",
]
