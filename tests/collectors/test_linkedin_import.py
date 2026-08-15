import json
from pathlib import Path

import pytest

from app.collectors.linkedin_import import LinkedInImportCollector
from app.schemas.job import JobSource


@pytest.mark.asyncio
async def test_csv_aliases_fallbacks_duplicates_and_invalid_rows(tmp_path: Path) -> None:
    export = tmp_path / "linkedin-jobs.csv"
    _write_text(
        export,
        "job_title,company_name,location,detailUrl,applyUrl,id,job_description\n"
        "Applied AI Engineer,Acme,Remote,https://linkedin.com/jobs/view/1,"
        "https://careers.acme.test/1,1,Build agents\n"
        "Applied AI Engineer,Acme,Remote,https://linkedin.com/jobs/view/1,"
        "https://careers.acme.test/1,1,Build agents\n"
        "Backend AI Engineer,Example,Bengaluru,https://linkedin.com/jobs/view/2,,,\n"
        "Invalid Row,,,,,3,\n",
    )

    batch = await LinkedInImportCollector().collect(export)

    assert len(batch.jobs) == 2
    assert batch.duplicate_records == 1
    assert batch.skipped_records == 1
    first, second = batch.jobs
    assert first.source is JobSource.LINKEDIN_IMPORT
    assert str(first.apply_url) == "https://careers.acme.test/1"
    assert first.source_metadata["external_application"] is True
    assert second.description == ""
    assert second.apply_url == second.job_url


@pytest.mark.asyncio
async def test_json_alternative_fields_and_external_apply_url(tmp_path: Path) -> None:
    export = tmp_path / "linkedin-jobs.json"
    _write_text(
        export,
        json.dumps(
            {
                "jobs": [
                    {
                        "jobId": "json-1",
                        "jobTitle": "Forward Deployed Engineer",
                        "companyName": "Example AI",
                        "jobLocation": "Bengaluru",
                        "linkedinUrl": "https://linkedin.com/jobs/view/json-1",
                        "external_apply_url": "https://jobs.example.ai/json-1",
                        "date": "2026-08-15",
                    }
                ]
            }
        ),
    )

    batch = await LinkedInImportCollector().collect(export)

    assert batch.skipped_records == 0
    assert len(batch.jobs) == 1
    job = batch.jobs[0]
    assert job.external_id == "json-1"
    assert job.description == ""
    assert str(job.apply_url) == "https://jobs.example.ai/json-1"
    assert job.posted_at is not None


def _write_text(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
