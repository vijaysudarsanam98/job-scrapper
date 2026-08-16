from collections.abc import Mapping, Sequence
from typing import Any

import httpx
import structlog
from tenacity import AsyncRetrying, RetryCallState, retry_if_exception, stop_after_attempt
from tenacity.wait import wait_exponential

logger = structlog.get_logger(__name__)

APOLLO_API_BASE_URL = "https://api.apollo.io"
_SEARCH_PATH = "/api/v1/mixed_people/search"


class ApolloError(Exception):
    """An Apollo People Search request failed."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.retryable = retryable


class ApolloPerson:
    """A person returned by Apollo People Search, reduced to public professional fields."""

    __slots__ = ("name", "title", "organization", "linkedin_url", "location", "organization_url")

    def __init__(
        self,
        *,
        name: str,
        title: str,
        organization: str,
        linkedin_url: str,
        location: str = "",
        organization_url: str = "",
    ) -> None:
        self.name = name
        self.title = title
        self.organization = organization
        self.linkedin_url = linkedin_url
        self.location = location
        self.organization_url = organization_url


class ApolloPeopleClient:
    """Search Apollo for public professional profiles.

    Only the documented People Search endpoint is called. Email unlock and enrichment
    endpoints consume Apollo credits and expose personal contact details, so they are
    deliberately never requested; masked email and phone fields are discarded on read.
    """

    def __init__(
        self,
        *,
        api_key: str,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 20.0,
        max_attempts: int = 3,
        retry_wait_seconds: float = 0.5,
        per_page: int = 5,
    ) -> None:
        if not api_key.strip():
            raise ValueError("APOLLO_API_KEY is required")
        self._api_key = api_key.strip()
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=APOLLO_API_BASE_URL,
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=True,
        )
        self._max_attempts = max_attempts
        self._retry_wait_seconds = retry_wait_seconds
        self._per_page = max(1, min(per_page, 25))

    async def __aenter__(self) -> "ApolloPeopleClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def search_people(
        self,
        *,
        organization: str,
        titles: Sequence[str],
        locations: Sequence[str] = (),
    ) -> list[ApolloPerson]:
        organization = organization.strip()
        if not organization:
            return []

        payload: dict[str, Any] = {
            "q_organization_name": organization,
            "page": 1,
            "per_page": self._per_page,
        }
        if titles:
            payload["person_titles"] = list(titles)
        if locations:
            payload["person_locations"] = list(locations)

        body = await self._post_json(_SEARCH_PATH, payload, identifier=organization)
        if not isinstance(body, Mapping):
            raise ApolloError("Apollo returned an unexpected response shape")

        raw_people = body.get("people")
        if not isinstance(raw_people, list):
            raw_people = body.get("contacts")
        if not isinstance(raw_people, list):
            return []

        people: list[ApolloPerson] = []
        for raw in raw_people:
            person = _parse_person(raw)
            if person is not None:
                people.append(person)
        return people

    async def _post_json(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        identifier: str,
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
                    response = await self._client.post(
                        path,
                        json=dict(payload),
                        headers={
                            "x-api-key": self._api_key,
                            "Content-Type": "application/json",
                            "Accept": "application/json",
                            "Cache-Control": "no-cache",
                        },
                    )
                except (httpx.TimeoutException, httpx.NetworkError) as exc:
                    raise ApolloError(
                        f"Apollo request failed: {type(exc).__name__}",
                        retryable=True,
                    ) from exc

                if response.is_error:
                    retryable = response.status_code == 429 or response.status_code >= 500
                    raise ApolloError(
                        f"Apollo returned HTTP {response.status_code}",
                        status_code=response.status_code,
                        retryable=retryable,
                    )
                try:
                    return response.json()
                except ValueError as exc:
                    raise ApolloError("Apollo returned invalid JSON") from exc

        raise RuntimeError("retry loop exited without a response")  # pragma: no cover

    def _log_retry(self, retry_state: RetryCallState) -> None:
        exception = retry_state.outcome.exception() if retry_state.outcome else None
        logger.warning(
            "apollo_search_retrying",
            attempt=retry_state.attempt_number,
            error=str(exception),
        )


def _parse_person(raw: Any) -> ApolloPerson | None:
    if not isinstance(raw, Mapping):
        return None
    linkedin_url = _text(raw.get("linkedin_url"))
    if not linkedin_url.startswith(("http://", "https://")):
        return None
    name = _text(raw.get("name")) or " ".join(
        part for part in (_text(raw.get("first_name")), _text(raw.get("last_name"))) if part
    )
    title = _text(raw.get("title"))
    if not name or not title:
        return None

    organization = _as_mapping(raw.get("organization"))
    organization_name = _text(organization.get("name")) or _text(raw.get("organization_name"))
    if not organization_name:
        return None

    location = ", ".join(
        part
        for part in (_text(raw.get("city")), _text(raw.get("state")), _text(raw.get("country")))
        if part
    )
    organization_url = _text(organization.get("website_url"))
    if not organization_url.startswith(("http://", "https://")):
        organization_url = ""

    return ApolloPerson(
        name=name[:200],
        title=title[:300],
        organization=organization_name[:300],
        linkedin_url=linkedin_url,
        location=location[:300],
        organization_url=organization_url,
    )


def _is_retryable(exception: BaseException) -> bool:
    return isinstance(exception, ApolloError) and exception.retryable


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""
