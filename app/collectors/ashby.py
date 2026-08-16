import hashlib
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


class AshbyCollector(PublicAPICollector):
    """Collect currently published jobs from one Ashby job board."""

    source = JobSource.ASHBY
    provider_name = "Ashby"
    api_base_url = "https://api.ashbyhq.com"

    async def collect(self, board: str) -> list[NormalizedJob]:
        return (await self.collect_batch(board)).jobs

    async def collect_batch(self, board: str) -> CollectorBatch:
        identifier = require_identifier(board, provider=self.provider_name)
        payload = await self._get_json(
            f"/posting-api/job-board/{identifier}",
            identifier=identifier,
            params={"includeCompensation": "true"},
        )
        raw_jobs = payload.get("jobs") if isinstance(payload, Mapping) else None
        if not isinstance(raw_jobs, list):
            raise CollectorError(
                source=self.source,
                message="Ashby returned an unexpected response shape",
                details={"identifier": identifier},
            )

        scraped_at = self._now()
        jobs: list[NormalizedJob] = []
        skipped = 0
        invalid = 0
        for raw_job in raw_jobs:
            try:
                if not isinstance(raw_job, Mapping):
                    raise ValueError("job is not an object")
                if raw_job.get("isListed") is False:
                    skipped += 1
                    continue
                jobs.append(self._normalize(raw_job, identifier, scraped_at))
            except (ValidationError, ValueError) as exc:
                skipped += 1
                invalid += 1
                logger.warning("ashby_job_skipped", board=identifier, error=str(exc))

        if raw_jobs and not jobs and invalid:
            raise CollectorError(
                source=self.source,
                message="Ashby returned jobs, but none could be normalized",
                details={"identifier": identifier, "skipped_records": skipped},
            )
        return CollectorBatch(
            source=self.source,
            identifier=identifier,
            jobs=jobs,
            skipped_records=skipped,
        )

    @staticmethod
    def _normalize(raw: Mapping[str, Any], board: str, scraped_at: datetime) -> NormalizedJob:
        job_url = as_text(raw.get("jobUrl"))
        locations = [as_text(raw.get("location"))]
        secondary = raw.get("secondaryLocations")
        if isinstance(secondary, list):
            locations.extend(
                as_text(item.get("location")) for item in secondary if isinstance(item, Mapping)
            )
        location = ", ".join(dict.fromkeys(item for item in locations if item))
        workplace_type = _workplace_type(as_text(raw.get("workplaceType")))
        compensation = as_mapping(raw.get("compensation"))
        salary_min, salary_max, currency = _salary(compensation)
        return NormalizedJob(
            external_id=_external_id(job_url),
            title=as_text(raw.get("title")),
            company=display_name(board),
            location=location,
            remote=bool(raw.get("isRemote")) or workplace_type is WorkplaceType.REMOTE,
            workplace_type=workplace_type,
            description=html_to_text(
                as_text(raw.get("descriptionPlain")) or as_text(raw.get("descriptionHtml"))
            ),
            job_url=job_url,
            apply_url=as_text(raw.get("applyUrl")) or job_url,
            source=JobSource.ASHBY,
            ats="ashby",
            posted_at=parse_datetime(raw.get("publishedAt")),
            scraped_at=scraped_at,
            salary_min=salary_min,
            salary_max=salary_max,
            currency=currency,
            source_metadata={
                "board": board,
                "department": raw.get("department"),
                "team": raw.get("team"),
                "employment_type": raw.get("employmentType"),
                "compensation_summary": compensation.get("compensationTierSummary"),
                "active": True,
            },
        )


def _external_id(job_url: str) -> str:
    return f"ashby-{hashlib.sha256(job_url.encode()).hexdigest()[:24]}"


def _workplace_type(value: str) -> WorkplaceType:
    return {
        "remote": WorkplaceType.REMOTE,
        "hybrid": WorkplaceType.HYBRID,
        "onsite": WorkplaceType.ONSITE,
        "on-site": WorkplaceType.ONSITE,
    }.get(value.casefold(), WorkplaceType.UNKNOWN)


def _salary(compensation: Mapping[str, Any]) -> tuple[int | None, int | None, str | None]:
    components = compensation.get("summaryComponents")
    if not isinstance(components, list):
        return None, None, None
    for component in components:
        if not isinstance(component, Mapping) or component.get("compensationType") != "Salary":
            continue
        minimum = component.get("minValue")
        maximum = component.get("maxValue")
        currency = as_text(component.get("currencyCode"))
        return (
            int(minimum)
            if isinstance(minimum, (int, float)) and not isinstance(minimum, bool) and minimum >= 0
            else None,
            int(maximum)
            if isinstance(maximum, (int, float)) and not isinstance(maximum, bool) and maximum >= 0
            else None,
            currency.upper() if len(currency) == 3 else None,
        )
    return None, None, None
