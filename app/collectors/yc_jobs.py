import asyncio
import json
import re
from collections.abc import Mapping
from typing import Any

import structlog
from bs4 import BeautifulSoup
from pydantic import ValidationError

from app.collectors.base import CollectorBatch
from app.collectors.errors import CollectorError
from app.collectors.public_api import PublicAPICollector, as_mapping, as_text
from app.collectors.record_normalizer import html_to_text, parse_datetime
from app.schemas.job import JobSource, NormalizedJob, WorkplaceType

logger = structlog.get_logger(__name__)

YC_INDIA_JOBS_PATH = "/jobs/role/all/india"
YC_JOB_LINK_PATTERN = re.compile(r"^/companies/[^/]+/jobs/[^/]+$")


class YCPublicJobsCollector(PublicAPICollector):
    """Collect public India jobs from YC and normalize schema.org JobPosting metadata."""

    source = JobSource.YC_JOBS
    provider_name = "YC Jobs"
    api_base_url = "https://www.ycombinator.com"
    accept = "text/html,application/xhtml+xml"

    def __init__(self, *, max_jobs: int = 100, detail_concurrency: int = 8, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._max_jobs = max(1, min(max_jobs, 200))
        self._detail_semaphore = asyncio.Semaphore(max(1, detail_concurrency))

    async def collect(self) -> CollectorBatch:
        listing_html = await self._get_text(YC_INDIA_JOBS_PATH, identifier="india")
        paths = _job_paths(listing_html)[: self._max_jobs]
        if not paths:
            raise CollectorError(
                source=self.source,
                message="YC Jobs returned no public job links",
                details={"identifier": "india"},
            )

        results = await asyncio.gather(*(self._collect_detail(path) for path in paths))
        jobs = [job for job in results if job is not None]
        skipped = len(paths) - len(jobs)
        if not jobs:
            raise CollectorError(
                source=self.source,
                message="YC Jobs returned links, but none could be normalized",
                details={"identifier": "india", "skipped_records": skipped},
            )
        return CollectorBatch(
            source=self.source,
            identifier="india",
            jobs=jobs,
            skipped_records=skipped,
        )

    async def _collect_detail(self, path: str) -> NormalizedJob | None:
        try:
            async with self._detail_semaphore:
                html = await self._get_text(path, identifier="india")
            payload = _job_posting_payload(html)
            return self._normalize(payload)
        except (CollectorError, ValidationError, ValueError, json.JSONDecodeError) as exc:
            logger.warning("yc_job_skipped", path=path, error=str(exc))
            return None

    def _normalize(self, raw: Mapping[str, Any]) -> NormalizedJob:
        organization = as_mapping(raw.get("hiringOrganization"))
        location = _location_text(raw.get("jobLocation"))
        workplace_type = (
            WorkplaceType.REMOTE
            if as_text(raw.get("jobLocationType")).casefold() == "telecommute"
            or "remote" in location.casefold()
            else WorkplaceType.UNKNOWN
        )
        job_url = as_text(raw.get("url"))
        return NormalizedJob(
            external_id=job_url.rstrip("/").rsplit("/", 1)[-1],
            title=as_text(raw.get("title")),
            company=as_text(organization.get("name")),
            location=location,
            remote=workplace_type is WorkplaceType.REMOTE,
            workplace_type=workplace_type,
            description=html_to_text(as_text(raw.get("description"))),
            job_url=job_url,
            apply_url=job_url,
            source=self.source,
            ats="yc_jobs",
            posted_at=parse_datetime(raw.get("datePosted")),
            scraped_at=self._now(),
            source_metadata={
                "employment_type": raw.get("employmentType"),
                "active": True,
                "organization_url": organization.get("sameAs"),
            },
        )


def _job_paths(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    return list(
        dict.fromkeys(
            href
            for anchor in soup.select("a[href]")
            if (href := anchor.get("href")) and YC_JOB_LINK_PATTERN.fullmatch(href)
        )
    )


def _job_posting_payload(html: str) -> Mapping[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        payload = json.loads(script.get_text())
        if isinstance(payload, Mapping) and payload.get("@type") == "JobPosting":
            return payload
    raise ValueError("YC job page did not contain JobPosting metadata")


def _location_text(value: Any) -> str:
    locations = value if isinstance(value, list) else [value]
    names: list[str] = []
    for location in locations:
        address = as_mapping(as_mapping(location).get("address"))
        parts = [
            as_text(address.get("addressLocality")),
            as_text(address.get("addressRegion")),
            as_text(address.get("addressCountry")),
        ]
        text = ", ".join(dict.fromkeys(part for part in parts if part))
        if text:
            names.append(text)
    return " / ".join(dict.fromkeys(names))
