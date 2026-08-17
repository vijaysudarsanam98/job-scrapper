from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.people.apollo_csv_import import load_apollo_contacts
from app.people.google_people import research_people_with_google
from app.schemas.job import JobSource, NormalizedJob
from app.schemas.matching import RankedJob
from app.schemas.people import ContactType, ResearchConfidence


def _job(company: str, external_id: str = "1", title: str = "AI Engineer") -> RankedJob:
    return RankedJob(
        job=NormalizedJob(
            external_id=external_id,
            title=title,
            company=company,
            job_url=f"https://boards.example.com/jobs/{external_id}",
            apply_url=f"https://boards.example.com/jobs/{external_id}",
            source=JobSource.GREENHOUSE,
            ats="greenhouse",
            posted_at=datetime(2026, 8, 15, tzinfo=UTC),
            scraped_at=datetime(2026, 8, 16, tzinfo=UTC),
        )
    )


def _client(payload: dict, status_code: int = 200) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json=payload)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


SEARCH_PAYLOAD = {
    "organic_results": [
        {
            "title": "Asha Rao - Technical Recruiter - Cloudflare | LinkedIn",
            "link": "https://www.linkedin.com/in/asha-rao",
            "snippet": "Technical Recruiter at Cloudflare. Bengaluru.",
        },
        {
            "title": "Dev Kumar - Engineering Manager",
            "link": "https://in.linkedin.com/in/dev-kumar",
            "snippet": "Engineering Manager at Cloudflare working on AI systems.",
        },
        {
            # A profile that only matched the query term somewhere on the page: no
            # employer mention in the title or snippet, so it must be rejected.
            "title": "Kris Dunn - Talent Acquisition (AI/SaaS/Security)",
            "link": "https://www.linkedin.com/in/kd1036",
            "snippet": "Talent leader and HR blogger.",
        },
        {
            # Employer-only headline carries no role to build a contact from.
            "title": "Bruce R. - Cloudflare",
            "link": "https://www.linkedin.com/in/broman23",
            "snippet": "Cloudflare",
        },
    ]
}


@pytest.mark.asyncio
async def test_google_search_attaches_verified_contacts_with_low_confidence() -> None:
    jobs = [_job("Cloudflare", "1", title="Software Engineer, AI Agents")]

    async with _client(SEARCH_PAYLOAD) as client:
        jobs_with_contacts, contacts_attached = await research_people_with_google(
            jobs,
            api_key="test-key",
            client=client,
        )

    assert (jobs_with_contacts, contacts_attached) == (1, 2)
    recruiter, leader = jobs[0].people
    assert recruiter.contact_type is ContactType.RECRUITER
    assert recruiter.name == "Asha Rao"
    assert leader.contact_type is ContactType.ENGINEERING_LEADER
    assert leader.name == "Dev Kumar"
    # Search-derived employment is inferred, never verified.
    assert all(person.confidence is ResearchConfidence.LOW for person in jobs[0].people)
    assert all(person.provider == "google_search" for person in jobs[0].people)
    # The draft names the exact opening the contact was attached to.
    assert "Software Engineer, AI Agents" in recruiter.message_draft
    assert "referral" in leader.message_draft


@pytest.mark.asyncio
async def test_google_search_skips_jobs_that_already_have_contacts() -> None:
    covered = _job("Cloudflare", "1")
    async with _client(SEARCH_PAYLOAD) as client:
        await research_people_with_google([covered], api_key="test-key", client=client)
    before = [person.name for person in covered.people]

    async with _client({"organic_results": []}) as client:
        jobs_with_contacts, contacts_attached = await research_people_with_google(
            [covered],
            api_key="test-key",
            client=client,
        )

    assert (jobs_with_contacts, contacts_attached) == (0, 0)
    assert [person.name for person in covered.people] == before


@pytest.mark.asyncio
async def test_google_search_access_failure_returns_no_contacts() -> None:
    jobs = [_job("Cloudflare")]

    async with _client({"error": "quota"}, status_code=403) as client:
        jobs_with_contacts, contacts_attached = await research_people_with_google(
            jobs,
            api_key="bad-key",
            client=client,
        )

    assert (jobs_with_contacts, contacts_attached) == (0, 0)
    assert jobs[0].people == []


@pytest.mark.asyncio
async def test_google_results_are_cached_and_reload_as_an_apollo_export(tmp_path: Path) -> None:
    cache = tmp_path / "exports" / "google-people.csv"
    jobs = [_job("Cloudflare")]

    async with _client(SEARCH_PAYLOAD) as client:
        await research_people_with_google(
            jobs,
            api_key="test-key",
            cache_path=cache,
            client=client,
        )

    assert cache.exists()
    # The cache round-trips through the same loader the Apollo export folder uses,
    # so the next run attaches these contacts from disk without a new search.
    grouped = await load_apollo_contacts(cache.parent)
    contacts = next(iter(grouped.values()))
    assert {contact.name for contact in contacts} == {"Asha Rao", "Dev Kumar"}
