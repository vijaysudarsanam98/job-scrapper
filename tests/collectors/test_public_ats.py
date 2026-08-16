from datetime import UTC, datetime

import httpx
import pytest

from app.collectors.ashby import AshbyCollector
from app.collectors.lever import LeverCollector
from app.collectors.smartrecruiters import SmartRecruitersCollector
from app.schemas.job import JobSource, WorkplaceType


@pytest.mark.asyncio
async def test_lever_paginates_and_normalizes_public_postings() -> None:
    offsets: list[int] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["skip"])
        offsets.append(offset)
        jobs = [
            {
                "id": str(index),
                "text": f"AI Engineer {index}",
                "categories": {"location": "Remote - India", "team": "AI"},
                "descriptionPlain": "Build production agents",
                "hostedUrl": f"https://jobs.lever.co/acme/{index}",
                "applyUrl": f"https://jobs.lever.co/acme/{index}/apply",
                "workplaceType": "remote",
                "createdAt": 1_786_800_000_000,
                "salaryRange": {"min": 100000, "max": 150000, "currency": "usd"},
            }
            for index in (range(1, 3) if offset == 0 else range(3, 4))
        ]
        return httpx.Response(200, json=jobs)

    async with httpx.AsyncClient(
        base_url="https://api.lever.co", transport=httpx.MockTransport(handler)
    ) as client:
        batch = await LeverCollector(client=client, page_size=2).collect_batch("acme")

    assert offsets == [0, 2]
    assert len(batch.jobs) == 3
    job = batch.jobs[0]
    assert job.source is JobSource.LEVER
    assert job.company == "Acme"
    assert job.workplace_type is WorkplaceType.REMOTE
    assert job.salary_min == 100000
    assert job.currency == "USD"


@pytest.mark.asyncio
async def test_ashby_ignores_unlisted_jobs_and_preserves_compensation() -> None:
    payload = {
        "apiVersion": "1",
        "jobs": [
            {
                "title": "Applied AI Engineer",
                "location": "Bengaluru",
                "secondaryLocations": [{"location": "Remote - India"}],
                "isListed": True,
                "isRemote": False,
                "workplaceType": "Hybrid",
                "descriptionHtml": "<p>Build <b>LLM systems</b></p>",
                "publishedAt": "2026-08-15T10:00:00Z",
                "jobUrl": "https://jobs.ashbyhq.com/acme/job-one",
                "applyUrl": "https://jobs.ashbyhq.com/acme/job-one/application",
                "compensation": {
                    "summaryComponents": [
                        {
                            "compensationType": "Salary",
                            "minValue": 2000000,
                            "maxValue": 3000000,
                            "currencyCode": "INR",
                        }
                    ]
                },
            },
            {
                "title": "Hidden role",
                "isListed": False,
                "jobUrl": "https://jobs.ashbyhq.com/acme/hidden",
            },
        ],
    }

    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(
        base_url="https://api.ashbyhq.com", transport=httpx.MockTransport(handler)
    ) as client:
        batch = await AshbyCollector(
            client=client, now=lambda: datetime(2026, 8, 16, tzinfo=UTC)
        ).collect_batch("acme")

    assert len(batch.jobs) == 1
    assert batch.skipped_records == 1
    job = batch.jobs[0]
    assert job.source is JobSource.ASHBY
    assert job.location == "Bengaluru, Remote - India"
    assert job.workplace_type is WorkplaceType.HYBRID
    assert job.description == "Build\nLLM systems"
    assert (job.salary_min, job.salary_max, job.currency) == (2000000, 3000000, "INR")


@pytest.mark.asyncio
async def test_smartrecruiters_fetches_posting_details() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/postings"):
            return httpx.Response(
                200,
                json={
                    "limit": 100,
                    "offset": 0,
                    "totalFound": 1,
                    "content": [{"id": "42", "name": "AI Engineer"}],
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "42",
                "name": "AI Engineer",
                "company": {"identifier": "acme", "name": "Acme AI"},
                "releasedDate": "2026-08-15T10:00:00Z",
                "location": {"city": "Bengaluru", "country": "IN", "remote": True},
                "applyUrl": "https://jobs.smartrecruiters.com/acme/42",
                "jobAd": {
                    "sections": {
                        "jobDescription": {"text": "<p>Build agents</p>"},
                        "qualifications": {"text": "Python and LLMs"},
                    }
                },
            },
        )

    async with httpx.AsyncClient(
        base_url="https://api.smartrecruiters.com", transport=httpx.MockTransport(handler)
    ) as client:
        jobs = await SmartRecruitersCollector(client=client).collect("acme")

    assert len(jobs) == 1
    job = jobs[0]
    assert job.source is JobSource.SMARTRECRUITERS
    assert job.company == "Acme AI"
    assert job.location == "Bengaluru, IN"
    assert job.remote is True
    assert job.description == "Build agents\n\nPython and LLMs"
