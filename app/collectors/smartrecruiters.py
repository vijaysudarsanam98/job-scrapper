import asyncio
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


class SmartRecruitersCollector(PublicAPICollector):
    """Collect active postings from one SmartRecruiters company."""

    source = JobSource.SMARTRECRUITERS
    provider_name = "SmartRecruiters"
    api_base_url = "https://api.smartrecruiters.com"

    def __init__(
        self,
        *,
        page_size: int = 100,
        max_jobs: int = 500,
        detail_concurrency: int = 8,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._page_size = max(1, min(page_size, 100))
        self._max_jobs = max(1, max_jobs)
        self._detail_semaphore = asyncio.Semaphore(max(1, detail_concurrency))

    async def collect(self, company: str) -> list[NormalizedJob]:
        return (await self.collect_batch(company)).jobs

    async def collect_batch(self, company: str) -> CollectorBatch:
        identifier = require_identifier(company, provider=self.provider_name)
        summaries = await self._list_postings(identifier)
        details = await asyncio.gather(
            *(self._get_detail(identifier, summary) for summary in summaries)
        )
        scraped_at = self._now()
        jobs: list[NormalizedJob] = []
        invalid = 0
        for raw_job in details:
            try:
                jobs.append(self._normalize(raw_job, identifier, scraped_at))
            except (ValidationError, ValueError) as exc:
                invalid += 1
                logger.warning(
                    "smartrecruiters_job_skipped",
                    company=identifier,
                    external_id=raw_job.get("id"),
                    error=str(exc),
                )

        if summaries and not jobs:
            raise CollectorError(
                source=self.source,
                message="SmartRecruiters returned jobs, but none could be normalized",
                details={"identifier": identifier, "skipped_records": invalid},
            )
        return CollectorBatch(
            source=self.source,
            identifier=identifier,
            jobs=jobs,
            skipped_records=invalid,
        )

    async def _list_postings(self, company: str) -> list[Mapping[str, Any]]:
        summaries: list[Mapping[str, Any]] = []
        offset = 0
        while len(summaries) < self._max_jobs:
            payload = await self._get_json(
                f"/v1/companies/{company}/postings",
                identifier=company,
                params={"limit": self._page_size, "offset": offset},
            )
            content = payload.get("content") if isinstance(payload, Mapping) else None
            if not isinstance(content, list):
                raise CollectorError(
                    source=self.source,
                    message="SmartRecruiters returned an unexpected response shape",
                    details={"identifier": company},
                )
            valid = [item for item in content if isinstance(item, Mapping)]
            summaries.extend(valid[: self._max_jobs - len(summaries)])
            total = payload.get("totalFound")
            offset += len(content)
            if len(content) < self._page_size or (isinstance(total, int) and offset >= total):
                break
        return summaries

    async def _get_detail(self, company: str, summary: Mapping[str, Any]) -> Mapping[str, Any]:
        posting_id = str(summary.get("id") or summary.get("uuid") or "").strip()
        if not posting_id:
            return summary
        try:
            async with self._detail_semaphore:
                payload = await self._get_json(
                    f"/v1/companies/{company}/postings/{posting_id}",
                    identifier=company,
                )
            return payload if isinstance(payload, Mapping) else summary
        except CollectorError as exc:
            logger.warning(
                "smartrecruiters_detail_unavailable",
                company=company,
                posting_id=posting_id,
                error=str(exc),
            )
            return summary

    @staticmethod
    def _normalize(
        raw: Mapping[str, Any], company_identifier: str, scraped_at: datetime
    ) -> NormalizedJob:
        external_id = str(raw.get("id") or raw.get("uuid") or "").strip()
        company = as_mapping(raw.get("company"))
        location = as_mapping(raw.get("location"))
        remote = location.get("remote") is True
        apply_url = as_text(raw.get("applyUrl"))
        fallback_url = f"https://jobs.smartrecruiters.com/{company_identifier}/{external_id}"
        sections = as_mapping(as_mapping(raw.get("jobAd")).get("sections"))
        description_parts: list[str] = []
        for section in sections.values():
            text = as_text(as_mapping(section).get("text"))
            if text:
                description_parts.append(html_to_text(text))
        return NormalizedJob(
            external_id=external_id,
            title=as_text(raw.get("name")),
            company=as_text(company.get("name")) or display_name(company_identifier),
            location=", ".join(
                part
                for key in ("city", "region", "country")
                if (part := as_text(location.get(key)))
            ),
            remote=remote,
            workplace_type=WorkplaceType.REMOTE if remote else WorkplaceType.UNKNOWN,
            description="\n\n".join(description_parts),
            job_url=apply_url or fallback_url,
            apply_url=apply_url or fallback_url,
            source=JobSource.SMARTRECRUITERS,
            ats="smartrecruiters",
            posted_at=parse_datetime(raw.get("releasedDate")),
            scraped_at=scraped_at,
            source_metadata={
                "company_identifier": company_identifier,
                "department": as_mapping(raw.get("department")).get("label"),
                "employment_type": as_mapping(raw.get("typeOfEmployment")).get("label"),
                "experience_level": as_mapping(raw.get("experienceLevel")).get("label"),
                "active": raw.get("active", True),
            },
        )
