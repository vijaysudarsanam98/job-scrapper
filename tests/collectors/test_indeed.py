import httpx
import pytest

from app.collectors.errors import CollectorError
from app.collectors.indeed import IndeedCollector
from app.schemas.job import JobSource

FEED_URL = "https://feeds.example.test/indeed/jobs"


@pytest.mark.asyncio
async def test_successful_normalization() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": {
                    "results": [
                        {
                            "jobKey": "in-42",
                            "title": "GenAI Engineer",
                            "company": "Example Labs",
                            "formattedLocation": "Bengaluru, Karnataka",
                            "snippet": "<b>Build production LLM systems</b>",
                            "viewJobLink": "https://in.indeed.com/viewjob?jk=in-42",
                            "datePublished": 1786791600000,
                        }
                    ]
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        batch = await IndeedCollector(feed_url=FEED_URL, client=client).collect()

    job = batch.jobs[0]
    assert job.external_id == "in-42"
    assert job.title == "GenAI Engineer"
    assert job.description == "Build production LLM systems"
    assert job.source is JobSource.INDEED
    assert job.apply_url == job.job_url
    assert job.posted_at is not None


@pytest.mark.asyncio
async def test_malformed_result_shape_raises_collector_error() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": "shape"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        collector = IndeedCollector(feed_url=FEED_URL, client=client)
        with pytest.raises(CollectorError, match="unsupported result shape"):
            await collector.collect()


@pytest.mark.asyncio
async def test_retries_transient_server_failure() -> None:
    attempts = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503, json={"error": "unavailable"})
        return httpx.Response(
            200,
            json=[
                {
                    "jobkey": "success",
                    "title": "AI Engineer",
                    "company": "Acme",
                    "url": "https://in.indeed.com/viewjob?jk=success",
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        collector = IndeedCollector(
            feed_url=FEED_URL,
            client=client,
            max_attempts=3,
            retry_wait_seconds=0,
        )
        batch = await collector.collect()

    assert attempts == 3
    assert len(batch.jobs) == 1


@pytest.mark.asyncio
async def test_all_malformed_jobs_report_skipped_count() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"jobs": [{"title": "Missing URL and company"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        collector = IndeedCollector(feed_url=FEED_URL, client=client)
        with pytest.raises(CollectorError) as error:
            await collector.collect()

    assert error.value.details["skipped_records"] == 1
