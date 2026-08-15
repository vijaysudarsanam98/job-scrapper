from datetime import UTC, datetime

import httpx
import pytest

from app.collectors.errors import CollectorError
from app.collectors.naukri import NaukriCollector
from app.schemas.job import JobSource, WorkplaceType

FEED_URL = "https://feeds.example.test/naukri/jobs"


@pytest.mark.asyncio
async def test_successful_normalization_and_search_configuration() -> None:
    request_headers: httpx.Headers | None = None
    request_params: httpx.QueryParams | None = None

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_headers, request_params
        request_headers = request.headers
        request_params = request.url.params
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "jobId": "nk-123",
                        "jobTitle": "Applied AI Engineer",
                        "companyName": "Acme India",
                        "jobLocation": ["Bengaluru", "Remote"],
                        "jobDescription": "<p>Build RAG and agent workflows.</p>",
                        "jobUrl": "https://www.naukri.com/job-listings/nk-123",
                        "applyUrl": "https://careers.acme.test/jobs/123",
                        "createdDate": "2026-08-15T10:30:00Z",
                    }
                ]
            },
        )

    fixed_now = datetime(2026, 8, 16, tzinfo=UTC)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        collector = NaukriCollector(
            feed_url=FEED_URL,
            api_token="secret-token",
            keywords=["AI Engineer", "GenAI Engineer"],
            locations=["Bengaluru", "Remote"],
            client=client,
            now=lambda: fixed_now,
        )
        batch = await collector.collect()

    assert request_headers is not None
    assert request_headers["Authorization"] == "Bearer secret-token"
    assert request_params is not None
    assert request_params["keywords"] == "AI Engineer,GenAI Engineer"
    assert request_params["locations"] == "Bengaluru,Remote"
    assert batch.skipped_records == 0
    assert len(batch.jobs) == 1
    job = batch.jobs[0]
    assert job.external_id == "nk-123"
    assert job.title == "Applied AI Engineer"
    assert job.company == "Acme India"
    assert job.location == "Bengaluru, Remote"
    assert job.description == "Build RAG and agent workflows."
    assert job.source is JobSource.NAUKRI
    assert job.workplace_type is WorkplaceType.REMOTE
    assert str(job.apply_url) == "https://careers.acme.test/jobs/123"
    assert job.source_metadata["external_application"] is True
    assert job.scraped_at == fixed_now


@pytest.mark.asyncio
async def test_missing_optional_fields_use_safe_fallbacks() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "title": "AI Engineer",
                    "company": "Example",
                    "url": "https://www.naukri.com/job-listings/generated-id",
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        batch = await NaukriCollector(feed_url=FEED_URL, client=client).collect()

    job = batch.jobs[0]
    assert job.external_id.startswith("generated-")
    assert job.description == ""
    assert job.location == ""
    assert job.posted_at is None
    assert job.apply_url == job.job_url


@pytest.mark.asyncio
async def test_http_failure_is_typed_and_not_retried_for_403() -> None:
    attempts = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(403, json={"error": "forbidden"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        collector = NaukriCollector(
            feed_url=FEED_URL,
            client=client,
            max_attempts=3,
            retry_wait_seconds=0,
        )
        with pytest.raises(CollectorError) as error:
            await collector.collect()

    assert attempts == 1
    assert error.value.status_code == 403
    assert error.value.retryable is False


@pytest.mark.asyncio
async def test_invalid_job_does_not_discard_valid_jobs() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": "Missing company and URL"},
                    {
                        "id": "valid",
                        "title": "Backend AI Engineer",
                        "company": "Valid Co",
                        "url": "https://www.naukri.com/job-listings/valid",
                    },
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        batch = await NaukriCollector(feed_url=FEED_URL, client=client).collect()

    assert batch.skipped_records == 1
    assert [job.external_id for job in batch.jobs] == ["valid"]
