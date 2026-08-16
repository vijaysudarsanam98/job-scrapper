from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.collectors.serpapi import SerpApiGoogleJobsCollector
from app.schemas.job import JobSource, WorkplaceType


@pytest.mark.asyncio
async def test_serpapi_paginates_normalizes_and_preserves_publishers() -> None:
    requests: list[httpx.Request] = []
    now = datetime(2026, 8, 16, 12, 0, tzinfo=UTC)

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url.params["api_key"] == "test-key"
        token = request.url.params.get("next_page_token")
        first_job = {
            "job_id": "google-1",
            "title": "Software Engineer, AI Products",
            "company_name": "Acme AI",
            "location": "Bengaluru, Karnataka, India",
            "via": "Indeed",
            "share_link": "https://www.google.com/search?job=1",
            "description": "Build RAG and agent workflows.",
            "detected_extensions": {
                "posted_at": "2 days ago",
                "schedule_type": "Full-time",
            },
            "apply_options": [{"title": "Indeed", "link": "https://in.indeed.com/viewjob?jk=1"}],
        }
        if not token:
            return httpx.Response(
                200,
                json={
                    "jobs_results": [first_job, {"title": "Missing company"}],
                    "serpapi_pagination": {"next_page_token": "page-2"},
                },
            )
        return httpx.Response(
            200,
            json={
                "jobs_results": [
                    first_job,
                    {
                        "job_id": "google-2",
                        "title": "AI Engineer",
                        "company_name": "Startup AI",
                        "location": "India",
                        "via": "Naukri",
                        "share_link": "https://www.google.com/search?job=2",
                        "description": "Build production LLM applications.",
                        "extensions": ["Work from home", "5 hours ago", "Full-time"],
                        "detected_extensions": {
                            "posted_at": "5 hours ago",
                            "schedule_type": "Full-time",
                            "work_from_home": True,
                        },
                        "apply_options": [
                            {
                                "title": "Naukri",
                                "link": "https://www.naukri.com/job-listings-2",
                            }
                        ],
                    },
                ]
            },
        )

    async with httpx.AsyncClient(
        base_url="https://serpapi.com", transport=httpx.MockTransport(handler)
    ) as client:
        batch = await SerpApiGoogleJobsCollector(
            api_key="test-key",
            location="Bengaluru, Karnataka, India",
            max_pages=2,
            client=client,
            now=lambda: now,
        ).collect("AI software engineer Bangalore")

    assert len(requests) == 2
    assert requests[1].url.params["next_page_token"] == "page-2"
    assert len(batch.jobs) == 2
    assert batch.skipped_records == 1
    assert batch.duplicate_records == 1

    indeed, naukri = batch.jobs
    assert indeed.source is JobSource.GOOGLE_JOBS
    assert indeed.source_metadata["publisher"] == "Indeed"
    assert str(indeed.apply_url).startswith("https://in.indeed.com/")
    assert indeed.posted_at == now - timedelta(days=2)
    assert naukri.workplace_type is WorkplaceType.REMOTE
    assert naukri.source_metadata["publisher"] == "Naukri"
    assert str(naukri.apply_url).startswith("https://www.naukri.com/")


def test_serpapi_requires_a_key() -> None:
    with pytest.raises(ValueError, match="SERPAPI_API_KEY"):
        SerpApiGoogleJobsCollector(api_key="", location="Bengaluru")


@pytest.mark.asyncio
async def test_searchapi_compatible_response_shape() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/search"
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "title": "AI Engineer",
                        "company_name": "Acme",
                        "location": "Bangalore, India",
                        "via": "via Indeed",
                        "description": "Build agentic AI systems",
                        "detected_extensions": {
                            "posted_at": "1 day ago",
                            "schedule": "Full-time",
                        },
                        "apply_link": "https://in.indeed.com/viewjob?jk=searchapi-1",
                        "apply_links": [
                            {
                                "source": "Indeed",
                                "link": "https://in.indeed.com/viewjob?jk=searchapi-1",
                            }
                        ],
                        "sharing_link": "https://www.google.com/search?job=searchapi-1",
                    }
                ],
                "pagination": {},
            },
        )

    async with httpx.AsyncClient(
        base_url="https://www.searchapi.io", transport=httpx.MockTransport(handler)
    ) as client:
        batch = await SerpApiGoogleJobsCollector(
            api_key="test-key",
            location="Bengaluru",
            provider="searchapi",
            client=client,
            now=lambda: datetime(2026, 8, 16, tzinfo=UTC),
        ).collect("AI engineer Bangalore")

    assert len(batch.jobs) == 1
    assert batch.jobs[0].source_metadata["provider"] == "searchapi"
    assert batch.jobs[0].source_metadata["publisher"] == "Indeed"
    assert str(batch.jobs[0].apply_url).startswith("https://in.indeed.com/")
