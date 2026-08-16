import asyncio
import html
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from tenacity import AsyncRetrying, RetryCallState, retry_if_exception, stop_after_attempt
from tenacity.wait import wait_exponential

from app.collectors.base import CollectorBatch
from app.collectors.errors import CollectorError
from app.schemas.job import JobSource, NormalizedJob, WorkplaceType

logger = structlog.get_logger(__name__)

GREENHOUSE_API_BASE_URL = "https://boards-api.greenhouse.io/v1"
BOARD_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


class _GreenhouseBoard(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1)


class _GreenhouseLocation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = ""


class _GreenhouseDepartment(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: int | str
    name: str = ""


class _GreenhouseOffice(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: int | str
    name: str = ""
    location: str | None = None


class _GreenhouseJob(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | str
    internal_job_id: int | str | None = None
    title: str = Field(min_length=1)
    location: _GreenhouseLocation | None = None
    absolute_url: str = Field(min_length=1)
    content: str = ""
    updated_at: datetime | None = None
    first_published: datetime | None = None
    application_deadline: datetime | None = None
    requisition_id: str | None = None
    language: str | None = None
    metadata: Any = None
    departments: list[_GreenhouseDepartment] = Field(default_factory=list)
    offices: list[_GreenhouseOffice] = Field(default_factory=list)


class _GreenhouseJobsEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    jobs: list[dict[str, Any]]


class GreenhouseCollector:
    """Collect all published jobs from one Greenhouse board via its public API."""

    source = JobSource.GREENHOUSE

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 20.0,
        max_attempts: int = 3,
        retry_wait_seconds: float = 0.5,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=GREENHOUSE_API_BASE_URL,
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=True,
            headers={"Accept": "application/json", "User-Agent": "ai-job-discovery-agent/0.2"},
        )
        self._max_attempts = max_attempts
        self._retry_wait_seconds = retry_wait_seconds
        self._now = now or (lambda: datetime.now(UTC))

    async def __aenter__(self) -> "GreenhouseCollector":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def collect(self, board_token: str) -> list[NormalizedJob]:
        return (await self.collect_batch(board_token)).jobs

    async def collect_batch(self, board_token: str) -> CollectorBatch:
        token = board_token.strip()
        if not BOARD_TOKEN_PATTERN.fullmatch(token):
            raise CollectorError(
                source=self.source,
                board_token=token,
                message="Invalid Greenhouse board token",
                retryable=False,
            )

        board_payload, jobs_payload = await asyncio.gather(
            self._get_json(f"/boards/{token}", board_token=token),
            self._get_json(
                f"/boards/{token}/jobs",
                board_token=token,
                params={"content": "true"},
            ),
        )

        try:
            board = _GreenhouseBoard.model_validate(board_payload)
            envelope = _GreenhouseJobsEnvelope.model_validate(jobs_payload)
        except ValidationError as exc:
            raise CollectorError(
                source=self.source,
                board_token=token,
                message="Greenhouse returned an unexpected response shape",
                retryable=False,
                details={"validation_errors": exc.error_count()},
            ) from exc

        scraped_at = self._now()
        jobs: list[NormalizedJob] = []
        invalid_count = 0
        for raw_job in envelope.jobs:
            try:
                source_job = _GreenhouseJob.model_validate(raw_job)
                jobs.append(self._normalize(source_job, company=board.name, scraped_at=scraped_at))
            except (ValidationError, ValueError) as exc:
                invalid_count += 1
                logger.error(
                    "greenhouse_job_invalid",
                    board_token=token,
                    external_id=raw_job.get("id"),
                    error=str(exc),
                )

        if envelope.jobs and not jobs:
            raise CollectorError(
                source=self.source,
                board_token=token,
                message="Greenhouse returned jobs, but none could be normalized",
                retryable=False,
                details={"invalid_jobs": invalid_count},
            )

        logger.info(
            "greenhouse_collection_complete",
            board_token=token,
            company=board.name,
            jobs_collected=len(jobs),
            invalid_jobs=invalid_count,
        )
        return CollectorBatch(
            source=self.source,
            identifier=token,
            jobs=jobs,
            skipped_records=invalid_count,
        )

    async def _get_json(
        self,
        path: str,
        *,
        board_token: str,
        params: dict[str, str] | None = None,
    ) -> Any:
        retrying = AsyncRetrying(
            stop=stop_after_attempt(self._max_attempts),
            wait=wait_exponential(
                multiplier=self._retry_wait_seconds,
                min=self._retry_wait_seconds,
                max=max(self._retry_wait_seconds, 8),
            ),
            retry=retry_if_exception(_is_retryable),
            before_sleep=self._log_retry,
            reraise=True,
        )

        async for attempt in retrying:
            with attempt:
                try:
                    response = await self._client.get(path, params=params)
                except (httpx.TimeoutException, httpx.NetworkError) as exc:
                    raise CollectorError(
                        source=self.source,
                        board_token=board_token,
                        message=f"Greenhouse request failed: {type(exc).__name__}",
                        retryable=True,
                    ) from exc

                if response.is_error:
                    retryable = response.status_code == 429 or response.status_code >= 500
                    raise CollectorError(
                        source=self.source,
                        board_token=board_token,
                        status_code=response.status_code,
                        message=f"Greenhouse returned HTTP {response.status_code}",
                        retryable=retryable,
                    )

                try:
                    return response.json()
                except ValueError as exc:
                    raise CollectorError(
                        source=self.source,
                        board_token=board_token,
                        message="Greenhouse returned invalid JSON",
                        retryable=False,
                    ) from exc

        raise RuntimeError("retry loop exited without a response")  # pragma: no cover

    @staticmethod
    def _log_retry(retry_state: RetryCallState) -> None:
        exception = retry_state.outcome.exception() if retry_state.outcome else None
        logger.warning(
            "greenhouse_request_retrying",
            attempt=retry_state.attempt_number,
            error=str(exception),
        )

    @staticmethod
    def _normalize(
        source_job: _GreenhouseJob,
        *,
        company: str,
        scraped_at: datetime,
    ) -> NormalizedJob:
        location = source_job.location.name.strip() if source_job.location else ""
        workplace_type = _detect_workplace_type(source_job.title, location)
        return NormalizedJob(
            external_id=str(source_job.id),
            title=source_job.title.strip(),
            company=company.strip(),
            location=location,
            remote=workplace_type is WorkplaceType.REMOTE,
            workplace_type=workplace_type,
            description=_html_to_text(source_job.content),
            job_url=source_job.absolute_url,
            apply_url=source_job.absolute_url,
            source=JobSource.GREENHOUSE,
            ats="greenhouse",
            posted_at=source_job.first_published,
            source_updated_at=source_job.updated_at,
            scraped_at=scraped_at,
            source_metadata={
                "internal_job_id": source_job.internal_job_id,
                "requisition_id": source_job.requisition_id,
                "language": source_job.language,
                "application_deadline": (
                    source_job.application_deadline.isoformat()
                    if source_job.application_deadline
                    else None
                ),
                "metadata": source_job.metadata,
                "departments": [item.model_dump(mode="json") for item in source_job.departments],
                "offices": [item.model_dump(mode="json") for item in source_job.offices],
                "active": True,
            },
        )


def _is_retryable(exception: BaseException) -> bool:
    return isinstance(exception, CollectorError) and exception.retryable


def _html_to_text(value: str) -> str:
    decoded = value
    for _ in range(2):
        unescaped = html.unescape(decoded)
        if unescaped == decoded:
            break
        decoded = unescaped
    soup = BeautifulSoup(decoded, "html.parser")
    return "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())


def _detect_workplace_type(title: str, location: str) -> WorkplaceType:
    searchable = f"{title} {location}".casefold()
    if re.search(r"\bhybrid\b", searchable):
        return WorkplaceType.HYBRID
    if re.search(r"\b(remote|work from home|wfh|distributed)\b", searchable):
        return WorkplaceType.REMOTE
    if re.search(r"\b(on[ -]?site|in office)\b", searchable):
        return WorkplaceType.ONSITE
    return WorkplaceType.UNKNOWN
