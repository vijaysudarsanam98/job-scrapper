from collections.abc import Mapping
from datetime import datetime
from typing import Any

import structlog
from pydantic import ValidationError

from app.collectors.base import CollectorBatch
from app.collectors.errors import CollectorError
from app.collectors.public_api import (
    PublicAPICollector,
    as_mapping,
    as_text,
    display_name,
    require_identifier,
)
from app.collectors.record_normalizer import html_to_text, parse_datetime
from app.schemas.job import JobSource, NormalizedJob, WorkplaceType

logger = structlog.get_logger(__name__)


class LeverCollector(PublicAPICollector):
    """Collect published postings from one Lever site through its public API."""

    source = JobSource.LEVER
    provider_name = "Lever"
    api_base_url = "https://api.lever.co"

    def __init__(self, *, page_size: int = 100, max_jobs: int = 500, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._page_size = max(1, min(page_size, 100))
        self._max_jobs = max(1, max_jobs)

    async def collect(self, site: str) -> list[NormalizedJob]:
        return (await self.collect_batch(site)).jobs

    async def collect_batch(self, site: str) -> CollectorBatch:
        identifier = require_identifier(site, provider=self.provider_name)
        raw_jobs: list[Any] = []
        skip = 0
        while len(raw_jobs) < self._max_jobs:
            payload = await self._get_json(
                f"/v0/postings/{identifier}",
                identifier=identifier,
                params={"mode": "json", "skip": skip, "limit": self._page_size},
            )
            if not isinstance(payload, list):
                raise CollectorError(
                    source=self.source,
                    message="Lever returned an unexpected response shape",
                    retryable=False,
                    details={"identifier": identifier},
                )
            raw_jobs.extend(payload[: self._max_jobs - len(raw_jobs)])
            if len(payload) < self._page_size:
                break
            skip += len(payload)

        scraped_at = self._now()
        jobs: list[NormalizedJob] = []
        invalid = 0
        for raw_job in raw_jobs:
            try:
                if not isinstance(raw_job, Mapping):
                    raise ValueError("job is not an object")
                jobs.append(self._normalize(raw_job, identifier, scraped_at))
            except (ValidationError, ValueError) as exc:
                invalid += 1
                logger.warning(
                    "lever_job_skipped",
                    site=identifier,
                    external_id=raw_job.get("id") if isinstance(raw_job, Mapping) else None,
                    error=str(exc),
                )

        if raw_jobs and not jobs:
            raise CollectorError(
                source=self.source,
                message="Lever returned jobs, but none could be normalized",
                details={"identifier": identifier, "skipped_records": invalid},
            )
        return CollectorBatch(
            source=self.source,
            identifier=identifier,
            jobs=jobs,
            skipped_records=invalid,
        )

    @staticmethod
    def _normalize(raw: Mapping[str, Any], site: str, scraped_at: datetime) -> NormalizedJob:
        categories = as_mapping(raw.get("categories"))
        salary = as_mapping(raw.get("salaryRange"))
        workplace_type = _workplace_type(as_text(raw.get("workplaceType")))
        job_url = as_text(raw.get("hostedUrl"))
        apply_url = as_text(raw.get("applyUrl")) or job_url
        return NormalizedJob(
            external_id=str(raw.get("id") or "").strip(),
            title=as_text(raw.get("text")),
            company=display_name(site),
            location=as_text(categories.get("location")),
            remote=workplace_type is WorkplaceType.REMOTE,
            workplace_type=workplace_type,
            description=html_to_text(
                as_text(raw.get("descriptionPlain")) or as_text(raw.get("description"))
            ),
            job_url=job_url,
            apply_url=apply_url,
            source=JobSource.LEVER,
            ats="lever",
            posted_at=parse_datetime(raw.get("createdAt")),
            scraped_at=scraped_at,
            salary_min=_salary_value(salary.get("min")),
            salary_max=_salary_value(salary.get("max")),
            currency=_currency(salary.get("currency")),
            source_metadata={
                "site": site,
                "team": categories.get("team"),
                "department": categories.get("department"),
                "commitment": categories.get("commitment"),
                "country": raw.get("country"),
                "active": True,
            },
        )


def _workplace_type(value: str) -> WorkplaceType:
    return {
        "remote": WorkplaceType.REMOTE,
        "hybrid": WorkplaceType.HYBRID,
        "on-site": WorkplaceType.ONSITE,
        "onsite": WorkplaceType.ONSITE,
    }.get(value.casefold(), WorkplaceType.UNKNOWN)


def _salary_value(value: Any) -> int | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
        return int(value)
    return None


def _currency(value: Any) -> str | None:
    text = as_text(value)
    return text.upper() if len(text) == 3 else None
