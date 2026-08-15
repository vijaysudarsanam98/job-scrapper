from pydantic import BaseModel, ConfigDict, Field

from app.schemas.job import JobSource, NormalizedJob


class CollectorBatch(BaseModel):
    """Jobs and record-level diagnostics returned by one source operation."""

    model_config = ConfigDict(extra="forbid")

    source: JobSource
    identifier: str
    jobs: list[NormalizedJob] = Field(default_factory=list)
    skipped_records: int = Field(default=0, ge=0)
    duplicate_records: int = Field(default=0, ge=0)
