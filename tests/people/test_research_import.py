import json
from pathlib import Path

import pytest

from app.people.research_import import attach_people_research, load_people_research
from app.schemas.job import JobSource, NormalizedJob
from app.schemas.matching import RankedJob


def _contact() -> dict[str, object]:
    return {
        "name": "Ada Recruiter",
        "title": "Senior Technical Recruiter",
        "organization": "Acme",
        "contact_type": "recruiter",
        "linkedin_url": "https://www.linkedin.com/in/ada-recruiter",
        "why_relevant": "Recruits for Acme's AI engineering organization.",
        "research_summary": "Public profile lists technical recruiting at Acme.",
        "evidence_urls": ["https://www.linkedin.com/in/ada-recruiter"],
        "confidence": "high",
        "message_draft": "Hi Ada, I am interested in the AI Engineer opening.",
    }


@pytest.mark.asyncio
async def test_loads_and_attaches_people_by_normalized_job_url(tmp_path: Path) -> None:
    research_path = tmp_path / "apollo-people.json"
    research_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "generated_at": "2026-08-16T10:00:00Z",
                "jobs": [
                    {
                        "job_url": "https://example.com/jobs/1?utm_source=apollo",
                        "company": "Acme",
                        "job_title": "AI Engineer",
                        "contacts": [_contact()],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    jobs = [
        RankedJob(
            job=NormalizedJob(
                external_id="gh-1",
                title="AI Engineer",
                company="Acme",
                job_url="https://example.com/jobs/1",
                apply_url="https://example.com/jobs/1/apply",
                source=JobSource.GREENHOUSE,
                ats="greenhouse",
            )
        )
    ]

    research = await load_people_research(research_path)
    jobs_with_contacts, contacts_attached = attach_people_research(jobs, research)

    assert jobs_with_contacts == 1
    assert contacts_attached == 1
    assert jobs[0].people[0].name == "Ada Recruiter"


@pytest.mark.asyncio
async def test_rejects_duplicate_job_research_entries(tmp_path: Path) -> None:
    research_path = tmp_path / "duplicate.json"
    item = {
        "job_url": "https://example.com/jobs/1",
        "company": "Acme",
        "job_title": "AI Engineer",
        "contacts": [],
    }
    research_path.write_text(
        json.dumps({"schema_version": 1, "jobs": [item, item]}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate people research job URL"):
        await load_people_research(research_path)


@pytest.mark.asyncio
async def test_rejects_non_json_people_file(tmp_path: Path) -> None:
    research_path = tmp_path / "apollo-people.csv"
    research_path.write_text("not,json", encoding="utf-8")

    with pytest.raises(ValueError, match=r"must be a \.json file"):
        await load_people_research(research_path)
