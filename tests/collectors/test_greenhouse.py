from datetime import UTC, datetime

import httpx
import pytest

from app.collectors.errors import CollectorError
from app.collectors.greenhouse import GREENHOUSE_API_BASE_URL, GreenhouseCollector
from app.schemas.job import JobSource, WorkplaceType


def _board_response() -> dict[str, str]:
    return {"name": "Acme AI", "content": ""}


def _job_payload(job_id: int = 123) -> dict[str, object]:
    return {
        "id": job_id,
        "internal_job_id": 456,
        "title": "Senior AI Engineer",
        "updated_at": "2026-08-14T10:00:00Z",
        "first_published": "2026-08-10T09:00:00Z",
        "requisition_id": "AI-42",
        "location": {"name": "Remote - India"},
        "absolute_url": f"https://boards.greenhouse.io/acme/jobs/{job_id}",
        "language": "en",
        "content": "&lt;p&gt;Build RAG &amp;amp; agentic systems.&lt;/p&gt;",
        "metadata": [{"name": "Employment Type", "value": "Full-time"}],
        "departments": [{"id": 1, "name": "Engineering"}],
        "offices": [{"id": 2, "name": "India", "location": "India"}],
    }


@pytest.mark.asyncio
async def test_collects_and_normalizes_all_greenhouse_fields() -> None:
    observed_content_parameter = False

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal observed_content_parameter
        if request.url.path == "/v1/boards/acme":
            return httpx.Response(200, json=_board_response())
        if request.url.path == "/v1/boards/acme/jobs":
            observed_content_parameter = request.url.params.get("content") == "true"
            return httpx.Response(200, json={"jobs": [_job_payload()], "meta": {"total": 1}})
        return httpx.Response(404)

    client = httpx.AsyncClient(
        base_url=GREENHOUSE_API_BASE_URL,
        transport=httpx.MockTransport(handler),
    )
    fixed_now = datetime(2026, 8, 15, 6, 0, tzinfo=UTC)
    collector = GreenhouseCollector(client=client, now=lambda: fixed_now)

    jobs = await collector.collect("acme")
    await client.aclose()

    assert observed_content_parameter is True
    assert len(jobs) == 1
    job = jobs[0]
    assert job.external_id == "123"
    assert job.title == "Senior AI Engineer"
    assert job.company == "Acme AI"
    assert job.location == "Remote - India"
    assert job.remote is True
    assert job.workplace_type is WorkplaceType.REMOTE
    assert job.description == "Build RAG & agentic systems."
    assert str(job.apply_url) == "https://boards.greenhouse.io/acme/jobs/123"
    assert job.source is JobSource.GREENHOUSE
    assert job.ats == "greenhouse"
    assert job.posted_at == datetime(2026, 8, 10, 9, 0, tzinfo=UTC)
    assert job.source_updated_at == datetime(2026, 8, 14, 10, 0, tzinfo=UTC)
    assert job.scraped_at == fixed_now
    assert job.source_metadata["internal_job_id"] == 456
    assert job.source_metadata["departments"][0]["name"] == "Engineering"


@pytest.mark.asyncio
async def test_retries_retryable_http_responses() -> None:
    jobs_attempts = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal jobs_attempts
        if request.url.path == "/v1/boards/acme":
            return httpx.Response(200, json=_board_response())
        if request.url.path == "/v1/boards/acme/jobs":
            jobs_attempts += 1
            if jobs_attempts < 3:
                return httpx.Response(503, json={"error": "temporarily unavailable"})
            return httpx.Response(200, json={"jobs": [_job_payload()]})
        return httpx.Response(404)

    async with httpx.AsyncClient(
        base_url=GREENHOUSE_API_BASE_URL,
        transport=httpx.MockTransport(handler),
    ) as client:
        collector = GreenhouseCollector(client=client, max_attempts=3, retry_wait_seconds=0)
        jobs = await collector.collect("acme")

    assert jobs_attempts == 3
    assert len(jobs) == 1


@pytest.mark.asyncio
async def test_does_not_retry_not_found_board() -> None:
    board_attempts = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal board_attempts
        if request.url.path == "/v1/boards/missing":
            board_attempts += 1
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(200, json={"jobs": []})

    async with httpx.AsyncClient(
        base_url=GREENHOUSE_API_BASE_URL,
        transport=httpx.MockTransport(handler),
    ) as client:
        collector = GreenhouseCollector(client=client, max_attempts=3, retry_wait_seconds=0)
        with pytest.raises(CollectorError) as error:
            await collector.collect("missing")

    assert board_attempts == 1
    assert error.value.status_code == 404
    assert error.value.retryable is False


@pytest.mark.asyncio
async def test_rejects_invalid_board_token_before_http_request() -> None:
    requests = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(
        base_url=GREENHOUSE_API_BASE_URL,
        transport=httpx.MockTransport(handler),
    ) as client:
        collector = GreenhouseCollector(client=client)
        with pytest.raises(CollectorError, match="Invalid Greenhouse board token"):
            await collector.collect("../../etc/passwd")

    assert requests == 0


@pytest.mark.asyncio
async def test_keeps_valid_jobs_when_one_source_record_is_malformed() -> None:
    malformed = _job_payload(999)
    malformed["absolute_url"] = "not a URL"

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/jobs"):
            return httpx.Response(200, json={"jobs": [_job_payload(), malformed]})
        return httpx.Response(200, json=_board_response())

    async with httpx.AsyncClient(
        base_url=GREENHOUSE_API_BASE_URL,
        transport=httpx.MockTransport(handler),
    ) as client:
        collector = GreenhouseCollector(client=client)
        jobs = await collector.collect("acme")

    assert [job.external_id for job in jobs] == ["123"]
