import json
from datetime import UTC, datetime

import httpx
import pytest

from app.people.apollo_client import ApolloError, ApolloPeopleClient
from app.people.apollo_research import research_people_with_apollo
from app.schemas.job import JobSource, NormalizedJob
from app.schemas.matching import RankedJob
from app.schemas.people import ContactType


def _job(*, company: str, title: str = "AI Engineer", external_id: str = "1") -> RankedJob:
    return RankedJob(
        job=NormalizedJob(
            external_id=external_id,
            title=title,
            company=company,
            location="Bengaluru, India",
            description="Build agentic AI systems.",
            job_url=f"https://boards.example.com/jobs/{external_id}",
            apply_url=f"https://boards.example.com/jobs/{external_id}/apply",
            source=JobSource.GREENHOUSE,
            ats="greenhouse",
            posted_at=datetime(2026, 8, 15, tzinfo=UTC),
            scraped_at=datetime(2026, 8, 16, tzinfo=UTC),
        )
    )


def _person(name: str, title: str, organization: str) -> dict:
    return {
        "name": name,
        "title": title,
        "linkedin_url": f"https://www.linkedin.com/in/{name.lower().replace(' ', '-')}",
        "city": "Bengaluru",
        "state": "Karnataka",
        "country": "India",
        "email": "email_not_unlocked@domain.com",
        "organization": {"name": organization, "website_url": "https://acme.example.com"},
    }


def _client(handler) -> ApolloPeopleClient:
    transport = httpx.MockTransport(handler)
    return ApolloPeopleClient(
        api_key="test-key",
        client=httpx.AsyncClient(base_url="https://api.apollo.io", transport=transport),
        retry_wait_seconds=0.0,
    )


@pytest.mark.asyncio
async def test_apollo_attaches_recruiter_and_leader_and_searches_once_per_company() -> None:
    requests: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-api-key"] == "test-key"
        payload = json.loads(request.content)
        requests.append(payload)
        titles = payload["person_titles"]
        if "recruiter" in titles:
            return httpx.Response(
                200, json={"people": [_person("Asha Rao", "Technical Recruiter", "Acme")]}
            )
        return httpx.Response(
            200, json={"people": [_person("Dev Kumar", "Engineering Manager", "Acme")]}
        )

    jobs = [
        _job(company="Acme", external_id="1"),
        _job(company="Acme", external_id="2", title="GenAI Engineer"),
    ]
    async with _client(handler) as client:
        summary = await research_people_with_apollo(jobs, client=client)

    # One company means two searches total, not two per job.
    assert len(requests) == 2
    assert summary.companies_searched == 1
    assert summary.jobs_with_contacts == 2
    assert summary.contacts_attached == 4

    contacts = jobs[0].people
    assert [c.contact_type for c in contacts] == [
        ContactType.RECRUITER,
        ContactType.ENGINEERING_LEADER,
    ]
    assert contacts[0].name == "Asha Rao"
    assert str(contacts[0].linkedin_url).startswith("https://www.linkedin.com/in/")
    assert contacts[0].provider == "apollo"
    assert "Acme" in contacts[0].why_relevant
    assert contacts[0].message_draft.startswith("Hi Asha,")
    # The email/phone boundary: no personal contact detail is carried onto the model.
    assert not hasattr(contacts[0], "email")


@pytest.mark.asyncio
async def test_apollo_rejects_people_from_a_different_employer() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"people": [_person("Wrong Person", "Recruiter", "Totally Other Company")]}
        )

    jobs = [_job(company="Acme")]
    async with _client(handler) as client:
        summary = await research_people_with_apollo(jobs, client=client)

    assert summary.contacts_attached == 0
    assert jobs[0].people == []


@pytest.mark.asyncio
async def test_apollo_skips_people_without_a_public_profile_url() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "people": [
                    {"name": "No Profile", "title": "Recruiter", "organization": {"name": "Acme"}}
                ]
            },
        )

    jobs = [_job(company="Acme")]
    async with _client(handler) as client:
        summary = await research_people_with_apollo(jobs, client=client)

    assert summary.contacts_attached == 0


@pytest.mark.asyncio
async def test_apollo_leaves_existing_file_based_contacts_untouched() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"people": [_person("Asha Rao", "Recruiter", "Acme")]})

    job = _job(company="Acme")
    job.people = [
        _existing_contact(),
    ]
    async with _client(handler) as client:
        summary = await research_people_with_apollo([job], client=client)

    assert calls == 0
    assert summary.contacts_attached == 0
    assert job.people[0].name == "From File"


@pytest.mark.asyncio
async def test_apollo_company_failure_does_not_raise() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate limited"})

    jobs = [_job(company="Acme")]
    async with _client(handler) as client:
        summary = await research_people_with_apollo(jobs, client=client)

    assert summary.errors == 1
    assert summary.contacts_attached == 0


@pytest.mark.asyncio
async def test_apollo_unauthorized_is_not_retried() -> None:
    attempts = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(401, json={"error": "invalid key"})

    async with _client(handler) as client:
        with pytest.raises(ApolloError) as exc_info:
            await client.search_people(organization="Acme", titles=["recruiter"])

    assert attempts == 1
    assert exc_info.value.status_code == 401


def _existing_contact():
    from app.schemas.people import PotentialContact

    return PotentialContact(
        name="From File",
        title="Recruiter",
        organization="Acme",
        contact_type=ContactType.RECRUITER,
        linkedin_url="https://www.linkedin.com/in/from-file",
        why_relevant="Supplied by an earlier handoff.",
        research_summary="Loaded from a people-research JSON file.",
        message_draft="Hi there.",
    )
