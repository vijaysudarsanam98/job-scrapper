import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.collectors.errors import CollectorError
from app.collectors.indeed import IndeedImportCollector
from app.collectors.naukri import NaukriImportCollector
from app.schemas.job import JobSource, WorkplaceType


@pytest.mark.asyncio
async def test_naukri_csv_extension_export_is_normalized(tmp_path: Path) -> None:
    export = tmp_path / "naukri-jobs.csv"
    _write_text(
        export,
        "Job Title,Company Name,Location,Job URL,Posted Date,Job Description\n"
        "Applied AI Engineer,Acme India,Remote,"
        "https://www.naukri.com/job-listings/applied-ai-123,2026-08-15,Build agents\n"
        "Applied AI Engineer,Acme India,Remote,"
        "https://www.naukri.com/job-listings/applied-ai-123/,2026-08-15,Build agents\n"
        "Missing URL,Invalid Co,Bengaluru,,,\n",
    )

    fixed_now = datetime(2026, 8, 16, tzinfo=UTC)
    batch = await NaukriImportCollector(now=lambda: fixed_now).collect(export)

    assert len(batch.jobs) == 1
    assert batch.duplicate_records == 1
    assert batch.skipped_records == 1
    job = batch.jobs[0]
    assert job.source is JobSource.NAUKRI
    assert job.external_id.startswith("generated-")
    assert job.workplace_type is WorkplaceType.REMOTE
    assert job.description == "Build agents"
    assert job.posted_at == datetime(2026, 8, 15, tzinfo=UTC)
    assert job.scraped_at == fixed_now


@pytest.mark.asyncio
async def test_indeed_json_extension_export_preserves_external_apply_link(
    tmp_path: Path,
) -> None:
    export = tmp_path / "indeed-jobs.json"
    _write_text(
        export,
        json.dumps(
            [
                {
                    "Position Name": "GenAI Engineer",
                    "Company": "Example Labs",
                    "Location": "Bengaluru, Karnataka",
                    "URL": "https://in.indeed.com/viewjob?jk=in-42",
                    "Id": "in-42",
                    "Posted At": "2026-08-15T10:30:00Z",
                    "External Apply Link": "https://careers.example.test/jobs/42",
                    "Description HTML": "<p>Build <b>production LLM systems</b></p>",
                }
            ]
        ),
    )

    batch = await IndeedImportCollector().collect(export)

    assert batch.skipped_records == 0
    assert len(batch.jobs) == 1
    job = batch.jobs[0]
    assert job.external_id == "in-42"
    assert job.title == "GenAI Engineer"
    assert job.description == "Build\nproduction LLM systems"
    assert str(job.apply_url) == "https://careers.example.test/jobs/42"
    assert job.source_metadata["external_application"] is True


@pytest.mark.asyncio
async def test_xlsx_extension_export_is_supported(tmp_path: Path) -> None:
    export = tmp_path / "indeed-jobs.xlsx"
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.append(["Position Name", "Company", "Location", "URL", "Id"])
    worksheet.append(
        [
            "ML Platform Engineer",
            "Example AI",
            "Hyderabad",
            "https://in.indeed.com/viewjob?jk=xlsx-1",
            "xlsx-1",
        ]
    )
    workbook.save(export)
    workbook.close()

    batch = await IndeedImportCollector().collect(export)

    assert len(batch.jobs) == 1
    assert batch.jobs[0].external_id == "xlsx-1"
    assert batch.jobs[0].title == "ML Platform Engineer"


@pytest.mark.asyncio
async def test_import_record_limit_is_enforced(tmp_path: Path) -> None:
    export = tmp_path / "indeed-jobs.csv"
    _write_text(
        export,
        "Position Name,Company,URL\n"
        "AI Engineer,One,https://in.indeed.com/viewjob?jk=1\n"
        "AI Engineer,Two,https://in.indeed.com/viewjob?jk=2\n",
    )

    with pytest.raises(CollectorError, match="record limit"):
        await IndeedImportCollector(max_records=1).collect(export)


@pytest.mark.asyncio
async def test_corrupt_xlsx_reports_a_typed_import_error(tmp_path: Path) -> None:
    export = tmp_path / "indeed-jobs.xlsx"
    export.write_bytes(b"not an xlsx archive")

    with pytest.raises(CollectorError, match="XLSX file could not be read"):
        await IndeedImportCollector().collect(export)


def _write_text(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
