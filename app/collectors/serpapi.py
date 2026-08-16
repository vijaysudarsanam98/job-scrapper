import hashlib
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from pydantic import ValidationError

from app.collectors.base import CollectorBatch
from app.collectors.errors import CollectorError
from app.collectors.public_api import PublicAPICollector, as_mapping, as_text
from app.collectors.record_normalizer import detect_workplace_type
from app.schemas.job import JobSource, NormalizedJob, WorkplaceType

logger = structlog.get_logger(__name__)


class SerpApiGoogleJobsCollector(PublicAPICollector):
    """Collect Google Jobs through the documented SerpApi or SearchApi API."""

    source = JobSource.GOOGLE_JOBS
    provider_name = "SerpApi Google Jobs"
    api_base_url = "https://serpapi.com"

    def __init__(
        self,
        *,
        api_key: str,
        location: str,
        country: str = "in",
        max_pages: int = 2,
        provider: str = "serpapi",
        **kwargs: Any,
    ) -> None:
        if not api_key.strip():
            raise ValueError("SERPAPI_API_KEY is required")
        provider = provider.casefold().strip()
        if provider == "serpapi":
            self.api_base_url = "https://serpapi.com"
            self.provider_name = "SerpApi Google Jobs"
            self._request_path = "/search.json"
        elif provider == "searchapi":
            self.api_base_url = "https://www.searchapi.io"
            self.provider_name = "SearchApi Google Jobs"
            self._request_path = "/api/v1/search"
        else:
            raise ValueError("GOOGLE_JOBS_API_PROVIDER must be serpapi or searchapi")
        self._api_key = api_key.strip()
        self._provider = provider
        self._location = location.strip()
        self._country = country.strip().casefold()
        self._max_pages = max(1, min(max_pages, 10))
        super().__init__(**kwargs)

    async def collect(self, query: str) -> CollectorBatch:
        query = query.strip()
        if not query:
            raise ValueError("SerpApi search query cannot be empty")

        jobs: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        skipped = 0
        duplicates = 0
        next_page_token = ""

        for _ in range(self._max_pages):
            params = {
                "engine": "google_jobs",
                "q": query,
                "location": self._location,
                "gl": self._country,
                "hl": "en",
                "api_key": self._api_key,
            }
            if next_page_token:
                params["next_page_token"] = next_page_token
            payload = await self._get_json(self._request_path, identifier=query, params=params)
            if not isinstance(payload, Mapping):
                raise CollectorError(
                    source=self.source,
                    message="SerpApi returned an unexpected response shape",
                    details={"identifier": query},
                )
            if error := as_text(payload.get("error")):
                raise CollectorError(source=self.source, message=f"SerpApi error: {error}")

            raw_jobs = payload.get("jobs_results")
            if raw_jobs is None:
                raw_jobs = payload.get("jobs", [])
            if not isinstance(raw_jobs, list):
                raise CollectorError(
                    source=self.source,
                    message="SerpApi jobs_results was not a list",
                    details={"identifier": query},
                )

            for raw_job in raw_jobs:
                try:
                    if not isinstance(raw_job, Mapping):
                        raise ValueError("job is not an object")
                    job = self._normalize(raw_job, query)
                    if job.external_id in seen_ids:
                        duplicates += 1
                        continue
                    seen_ids.add(job.external_id)
                    jobs.append(job)
                except (ValidationError, ValueError) as exc:
                    skipped += 1
                    logger.warning("serpapi_job_skipped", query=query, error=str(exc))

            pagination = as_mapping(payload.get("serpapi_pagination") or payload.get("pagination"))
            next_page_token = as_text(pagination.get("next_page_token"))
            if not next_page_token:
                break

        return CollectorBatch(
            source=self.source,
            identifier=query,
            jobs=jobs,
            skipped_records=skipped,
            duplicate_records=duplicates,
        )

    def _normalize(self, raw: Mapping[str, Any], query: str) -> NormalizedJob:
        detected = as_mapping(raw.get("detected_extensions"))
        extensions = _text_list(raw.get("extensions"))
        location = as_text(raw.get("location"))
        workplace_type = _workplace_type(location, extensions, detected)
        share_link = as_text(raw.get("share_link")) or as_text(raw.get("sharing_link"))
        apply_options = raw.get("apply_options") or raw.get("apply_links")
        apply_url, application_sources = _application_details(apply_options)
        apply_url = apply_url or as_text(raw.get("apply_link"))
        job_url = share_link or apply_url
        if not job_url:
            raise ValueError("missing Google Jobs or application URL")
        apply_url = apply_url or job_url
        raw_id = as_text(raw.get("job_id"))
        external_id = _external_id(raw_id, job_url)
        publisher = as_text(raw.get("via")) or (
            application_sources[0] if application_sources else "Google Jobs"
        )
        publisher = re.sub(r"^via\s+", "", publisher, flags=re.IGNORECASE)

        return NormalizedJob(
            external_id=external_id,
            title=as_text(raw.get("title")),
            company=as_text(raw.get("company_name")),
            location=location,
            remote=workplace_type is WorkplaceType.REMOTE,
            workplace_type=workplace_type,
            description=as_text(raw.get("description")),
            job_url=job_url,
            apply_url=apply_url,
            source=self.source,
            ats="google_jobs",
            posted_at=_relative_posted_at(as_text(detected.get("posted_at")), self._now()),
            scraped_at=self._now(),
            source_metadata={
                "active": True,
                "provider": self._provider,
                "publisher": publisher,
                "application_sources": application_sources,
                "query": query,
                "employment_type": detected.get("schedule_type") or detected.get("schedule"),
                "raw_posted_at": detected.get("posted_at"),
                "work_from_home": detected.get("work_from_home"),
                "external_application": apply_url != job_url,
            },
        )


def _application_details(value: Any) -> tuple[str, list[str]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return "", []
    links: list[str] = []
    sources: list[str] = []
    for option in value:
        if not isinstance(option, Mapping):
            continue
        link = as_text(option.get("link"))
        title = as_text(option.get("title")) or as_text(option.get("source"))
        if link:
            links.append(link)
        if title:
            sources.append(title)
    return (links[0] if links else ""), list(dict.fromkeys(sources))


def _workplace_type(
    location: str, extensions: list[str], detected: Mapping[str, Any]
) -> WorkplaceType:
    context = " ".join((location, *extensions))
    explicit = detect_workplace_type("", context)
    if explicit is WorkplaceType.HYBRID:
        return explicit
    if detected.get("work_from_home") is True:
        return WorkplaceType.REMOTE
    return explicit


def _relative_posted_at(value: str, now: datetime) -> datetime | None:
    current = now if now.tzinfo else now.replace(tzinfo=UTC)
    normalized = value.casefold().strip()
    if normalized in {"today", "just posted", "just now"}:
        return current
    if normalized == "yesterday":
        return current - timedelta(days=1)
    match = re.search(r"(\d+)\+?\s+(minute|hour|day|week|month)s?\s+ago", normalized)
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2)
    delta = {
        "minute": timedelta(minutes=amount),
        "hour": timedelta(hours=amount),
        "day": timedelta(days=amount),
        "week": timedelta(weeks=amount),
        "month": timedelta(days=30 * amount),
    }[unit]
    return current - delta


def _external_id(raw_id: str, job_url: str) -> str:
    if raw_id and len(raw_id) <= 255:
        return raw_id
    digest = hashlib.sha256((raw_id or job_url).encode()).hexdigest()
    return f"google-jobs-{digest[:24]}"


def _text_list(value: Any) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]
