import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, ClassVar

import httpx
import structlog
from tenacity import AsyncRetrying, RetryCallState, retry_if_exception, stop_after_attempt
from tenacity.wait import wait_exponential

from app.collectors.errors import CollectorError
from app.schemas.job import JobSource

logger = structlog.get_logger(__name__)


class PublicAPICollector:
    """Shared HTTP transport for documented, unauthenticated job-board APIs."""

    source: ClassVar[JobSource]
    provider_name: ClassVar[str]
    api_base_url: ClassVar[str]
    accept: ClassVar[str] = "application/json"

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
            base_url=self.api_base_url,
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=True,
            headers={
                "Accept": self.accept,
                "User-Agent": "ai-job-discovery-agent/0.4",
            },
        )
        self._max_attempts = max_attempts
        self._retry_wait_seconds = retry_wait_seconds
        self._now = now or (lambda: datetime.now(UTC))

    async def __aenter__(self) -> "PublicAPICollector":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _get_json(
        self,
        path: str,
        *,
        identifier: str,
        params: Mapping[str, str | int] | None = None,
    ) -> Any:
        response = await self._get_response(path, identifier=identifier, params=params)
        try:
            return response.json()
        except ValueError as exc:
            raise CollectorError(
                source=self.source,
                message=f"{self.provider_name} returned invalid JSON",
                retryable=False,
                details={"identifier": identifier},
            ) from exc

    async def _get_text(
        self,
        path: str,
        *,
        identifier: str,
        params: Mapping[str, str | int] | None = None,
    ) -> str:
        response = await self._get_response(path, identifier=identifier, params=params)
        return response.text

    async def _get_response(
        self,
        path: str,
        *,
        identifier: str,
        params: Mapping[str, str | int] | None = None,
    ) -> httpx.Response:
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
                        message=f"{self.provider_name} request failed: {type(exc).__name__}",
                        retryable=True,
                        details={"identifier": identifier},
                    ) from exc

                if response.is_error:
                    retryable = response.status_code == 429 or response.status_code >= 500
                    raise CollectorError(
                        source=self.source,
                        message=f"{self.provider_name} returned HTTP {response.status_code}",
                        status_code=response.status_code,
                        retryable=retryable,
                        details={"identifier": identifier},
                    )
                return response

        raise RuntimeError("retry loop exited without a response")  # pragma: no cover

    def _log_retry(self, retry_state: RetryCallState) -> None:
        exception = retry_state.outcome.exception() if retry_state.outcome else None
        logger.warning(
            "public_job_api_retrying",
            source=self.source,
            attempt=retry_state.attempt_number,
            error=str(exception),
        )


def require_identifier(value: str, *, provider: str) -> str:
    identifier = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", identifier):
        raise CollectorError(
            source=_PROVIDER_SOURCES[provider],
            message=f"Invalid {provider} board identifier",
            retryable=False,
        )
    return identifier


def display_name(identifier: str) -> str:
    return " ".join(part.capitalize() for part in identifier.replace("_", "-").split("-") if part)


def as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def as_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _is_retryable(exception: BaseException) -> bool:
    return isinstance(exception, CollectorError) and exception.retryable


_PROVIDER_SOURCES = {
    "Lever": JobSource.LEVER,
    "Ashby": JobSource.ASHBY,
    "SmartRecruiters": JobSource.SMARTRECRUITERS,
}
