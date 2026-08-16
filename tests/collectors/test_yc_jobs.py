import json
from datetime import UTC, datetime

import httpx
import pytest

from app.collectors.yc_jobs import YCPublicJobsCollector
from app.schemas.job import JobSource


@pytest.mark.asyncio
async def test_collects_yc_jobposting_metadata() -> None:
    job_path = "/companies/acme-ai/jobs/abc123-ai-engineer"
    listing = f'<html><a href="{job_path}">AI Engineer</a></html>'
    payload = {
        "@context": "https://schema.org/",
        "@type": "JobPosting",
        "title": "AI Engineer",
        "url": f"https://www.ycombinator.com{job_path}",
        "description": "<p>Build production LLM systems.</p>",
        "datePosted": "2026-08-15T10:00:00Z",
        "employmentType": "FULL_TIME",
        "hiringOrganization": {
            "@type": "Organization",
            "name": "Acme AI",
            "sameAs": "https://acme.example",
        },
        "jobLocation": [
            {
                "@type": "Place",
                "address": {
                    "@type": "PostalAddress",
                    "addressLocality": "Bengaluru",
                    "addressRegion": "Karnataka",
                    "addressCountry": "IN",
                },
            }
        ],
    }
    detail = '<html><script type="application/ld+json">' + json.dumps(payload) + "</script></html>"

    async def handler(request: httpx.Request) -> httpx.Response:
        body = listing if request.url.path.startswith("/jobs/") else detail
        return httpx.Response(200, text=body)

    async with httpx.AsyncClient(
        base_url="https://www.ycombinator.com",
        transport=httpx.MockTransport(handler),
    ) as client:
        batch = await YCPublicJobsCollector(
            client=client,
            now=lambda: datetime(2026, 8, 16, tzinfo=UTC),
        ).collect()

    assert batch.skipped_records == 0
    assert len(batch.jobs) == 1
    job = batch.jobs[0]
    assert job.source is JobSource.YC_JOBS
    assert job.title == "AI Engineer"
    assert job.company == "Acme AI"
    assert job.location == "Bengaluru, Karnataka, IN"
    assert job.description == "Build production LLM systems."
    assert job.source_metadata["employment_type"] == "FULL_TIME"
