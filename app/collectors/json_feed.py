from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog
from pydantic import ValidationError
from tenacity import AsyncRetrying, RetryCallState, retry_if_exception, stop_after_attempt
from tenacity.wait import wait_exponential

from app.collectors.base import CollectorBatch
from app.collectors.errors import CollectorError
from app.collectors.record_normalizer import JobFieldAliases, normalize_record
from app.schemas.job import JobSource, NormalizedJob

logger = structlog.get_logger(__name__)


class AuthorizedJSONFeedCollector:
    """Base for explicitly configured, authorized source feeds—not private site APIs."""

    source: JobSource
    ats: str
    aliases: JobFieldAliases

    def __init__(
        self,
        *,
        feed_url: str,
        api_token: str = "",
        keywords: list[str] | None = None,
        locations: list[str] | None = None,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 20.0,
        max_attempts: int = 3,
        retry_wait_seconds: float = 0.5,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        _validate_feed_url(feed_url, has_token=bool(api_token))
        self._feed_url = feed_url
        self._api_token = api_token
        self._keywords = keywords or []
        self._locations = locations or []
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=True,
            headers={"Accept": "application/json", "User-Agent": "ai-job-discovery-agent/0.2"},
        )
        self._max_attempts = max_attempts
        self._retry_wait_seconds = retry_wait_seconds
        self._now = now or (lambda: datetime.now(UTC))

    async def __aenter__(self) -> "AuthorizedJSONFeedCollector":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def collect(self) -> CollectorBatch:
        payload = await self._get_json()
        records = extract_record_list(payload, source=self.source, identifier=self._feed_url)
        scraped_at = self._now()
        jobs: list[NormalizedJob] = []
        skipped_records = 0

        for index, record in enumerate(records):
            if not isinstance(record, Mapping):
                skipped_records += 1
                logger.warning(
                    "source_record_skipped",
                    source=self.source,
                    record_index=index,
                    reason="record is not an object",
                )
                continue
            try:
                jobs.append(
                    normalize_record(
                        record,
                        source=self.source,
                        ats=self.ats,
                        aliases=self.aliases,
                        scraped_at=scraped_at,
                    )
                )
            except (ValidationError, ValueError) as exc:
                skipped_records += 1
                logger.warning(
                    "source_record_skipped",
                    source=self.source,
                    record_index=index,
                    reason=str(exc),
                )

        if records and not jobs:
            raise CollectorError(
                source=self.source,
                message=f"{self.source.value} feed contained no valid jobs",
                retryable=False,
                details={"skipped_records": skipped_records},
            )

        logger.info(
            "source_collection_complete",
            source=self.source,
            jobs_collected=len(jobs),
            skipped_records=skipped_records,
        )
        return CollectorBatch(
            source=self.source,
            identifier=self._feed_url,
            jobs=jobs,
            skipped_records=skipped_records,
        )

    async def _get_json(self) -> Any:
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
        headers = {"Authorization": f"Bearer {self._api_token}"} if self._api_token else None
        params = {
            key: value
            for key, value in {
                "keywords": ",".join(self._keywords),
                "locations": ",".join(self._locations),
            }.items()
            if value
        }

        async for attempt in retrying:
            with attempt:
                try:
                    response = await self._client.get(
                        self._feed_url,
                        headers=headers,
                        params=params,
                    )
                except (httpx.TimeoutException, httpx.NetworkError) as exc:
                    raise CollectorError(
                        source=self.source,
                        message=f"{self.source.value} feed request failed: {type(exc).__name__}",
                        retryable=True,
                    ) from exc

                if response.is_error:
                    retryable = response.status_code == 429 or response.status_code >= 500
                    raise CollectorError(
                        source=self.source,
                        status_code=response.status_code,
                        message=f"{self.source.value} feed returned HTTP {response.status_code}",
                        retryable=retryable,
                    )
                try:
                    return response.json()
                except ValueError as exc:
                    raise CollectorError(
                        source=self.source,
                        message=f"{self.source.value} feed returned invalid JSON",
                        retryable=False,
                    ) from exc

        raise RuntimeError("retry loop exited without a response")  # pragma: no cover

    def _log_retry(self, retry_state: RetryCallState) -> None:
        exception = retry_state.outcome.exception() if retry_state.outcome else None
        logger.warning(
            "source_request_retrying",
            source=self.source,
            attempt=retry_state.attempt_number,
            error=str(exception),
        )


def extract_record_list(payload: Any, *, source: JobSource, identifier: str) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, Mapping):
        for key in ("jobs", "results", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
        data = payload.get("data")
        if isinstance(data, list):
            return data
        if isinstance(data, Mapping):
            for key in ("jobs", "results", "items"):
                value = data.get(key)
                if isinstance(value, list):
                    return value
    raise CollectorError(
        source=source,
        message=f"{source.value} returned an unsupported result shape",
        retryable=False,
        details={"identifier": identifier},
    )


def _validate_feed_url(value: str, *, has_token: bool) -> None:
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("feed_url must be an absolute HTTP(S) URL")
    if parts.username or parts.password:
        raise ValueError("feed_url must not contain embedded credentials")
    if has_token and parts.scheme != "https" and parts.hostname not in {"localhost", "127.0.0.1"}:
        raise ValueError("authenticated feed URLs must use HTTPS")


def _is_retryable(exception: BaseException) -> bool:
    return isinstance(exception, CollectorError) and exception.retryable
