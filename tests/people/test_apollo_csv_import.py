from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.people.apollo_csv_import import attach_apollo_contacts, load_apollo_contacts
from app.schemas.job import JobSource, NormalizedJob
from app.schemas.matching import RankedJob
from app.schemas.people import ContactType

APOLLO_HEADER = (
    "First Name,Last Name,Title,Company,Email,Work Direct Phone,Mobile Phone,"
    "Person Linkedin Url,City,State,Country,Departments,Website\n"
)


def _job(company: str, external_id: str = "1") -> RankedJob:
    return RankedJob(
        job=NormalizedJob(
            external_id=external_id,
            title="AI Engineer",
            company=company,
            job_url=f"https://boards.example.com/jobs/{external_id}",
            apply_url=f"https://boards.example.com/jobs/{external_id}",
            source=JobSource.GREENHOUSE,
            ats="greenhouse",
            posted_at=datetime(2026, 8, 15, tzinfo=UTC),
            scraped_at=datetime(2026, 8, 16, tzinfo=UTC),
        )
    )


@pytest.mark.asyncio
async def test_apollo_export_loads_and_ignores_personal_contact_columns(tmp_path: Path) -> None:
    export = tmp_path / "apollo-contacts.csv"
    export.write_text(
        APOLLO_HEADER
        + "Asha,Rao,Technical Recruiter,Sarvam AI,asha@sarvam.ai,+91-80-1234,+91-99999,"
        "https://www.linkedin.com/in/asha-rao,Bengaluru,Karnataka,India,"
        "Human Resources,https://sarvam.ai\n"
        "Dev,Kumar,Director of Engineering,Sarvam AI,dev@sarvam.ai,,,"
        "https://www.linkedin.com/in/dev-kumar,Bengaluru,Karnataka,India,"
        "Engineering,https://sarvam.ai\n",
        encoding="utf-8",
    )

    grouped = await load_apollo_contacts(export)
    contacts = next(iter(grouped.values()))

    assert len(contacts) == 2
    # Recruiters sort first so they are the contact kept when a job caps at two.
    assert contacts[0].contact_type is ContactType.RECRUITER
    assert contacts[1].contact_type is ContactType.ENGINEERING_LEADER
    assert contacts[0].name == "Asha Rao"
    assert contacts[0].location == "Bengaluru, Karnataka, India"

    # The privacy boundary: nothing from the email or phone columns survives.
    serialized = contacts[0].model_dump_json()
    assert "asha@sarvam.ai" not in serialized
    assert "1234" not in serialized
    assert "99999" not in serialized


@pytest.mark.asyncio
async def test_apollo_export_attaches_to_jobs_by_company(tmp_path: Path) -> None:
    export = tmp_path / "apollo.csv"
    export.write_text(
        APOLLO_HEADER + "Asha,Rao,Technical Recruiter,Sarvam AI,,,,"
        "https://www.linkedin.com/in/asha-rao,Bengaluru,Karnataka,India,,\n",
        encoding="utf-8",
    )
    grouped = await load_apollo_contacts(export)
    # "Sarvam" and "Sarvam AI Technologies" both normalize onto the exported employer.
    jobs = [
        _job("Sarvam", "1"),
        _job("Sarvam AI Technologies Pvt Ltd", "2"),
        _job("Unrelated", "3"),
    ]

    jobs_with_contacts, contacts_attached = attach_apollo_contacts(jobs, grouped)

    assert (jobs_with_contacts, contacts_attached) == (2, 2)
    assert jobs[0].people[0].name == "Asha Rao"
    assert jobs[1].people[0].name == "Asha Rao"
    assert jobs[2].people == []


@pytest.mark.asyncio
async def test_apollo_export_skips_rows_without_a_profile_url(tmp_path: Path) -> None:
    export = tmp_path / "apollo.csv"
    export.write_text(
        APOLLO_HEADER
        + "No,Profile,Recruiter,Acme,,,,,Bengaluru,Karnataka,India,,\n"
        + "Asha,Rao,Recruiter,Acme,,,,"
        "www.linkedin.com/in/asha-rao,Bengaluru,Karnataka,India,,\n",
        encoding="utf-8",
    )

    grouped = await load_apollo_contacts(export)
    contacts = next(iter(grouped.values()))

    assert len(contacts) == 1
    # A bare linkedin.com host is upgraded to a valid absolute URL rather than dropped.
    assert str(contacts[0].linkedin_url) == "https://www.linkedin.com/in/asha-rao"


@pytest.mark.asyncio
async def test_apollo_export_with_no_usable_rows_is_rejected(tmp_path: Path) -> None:
    export = tmp_path / "apollo.csv"
    export.write_text(APOLLO_HEADER + "No,Profile,Recruiter,Acme,,,,,,,,,\n", encoding="utf-8")

    with pytest.raises(ValueError, match="no usable contacts"):
        await load_apollo_contacts(export)


@pytest.mark.asyncio
async def test_apollo_export_does_not_overwrite_existing_contacts(tmp_path: Path) -> None:
    export = tmp_path / "apollo.csv"
    export.write_text(
        APOLLO_HEADER + "Asha,Rao,Recruiter,Acme,,,,"
        "https://www.linkedin.com/in/asha-rao,Bengaluru,Karnataka,India,,\n",
        encoding="utf-8",
    )
    grouped = await load_apollo_contacts(export)
    job = _job("Acme")
    job.people = [next(iter(grouped.values()))[0].model_copy(update={"name": "From JSON Handoff"})]

    jobs_with_contacts, contacts_attached = attach_apollo_contacts([job], grouped)

    assert (jobs_with_contacts, contacts_attached) == (0, 0)
    assert job.people[0].name == "From JSON Handoff"


@pytest.mark.asyncio
async def test_apollo_exports_merge_across_a_directory(tmp_path: Path) -> None:
    folder = tmp_path / "apollo"
    folder.mkdir()
    (folder / "batch-1.csv").write_text(
        APOLLO_HEADER + "Asha,Rao,Technical Recruiter,Sarvam AI,,,,"
        "https://www.linkedin.com/in/asha-rao,Bengaluru,Karnataka,India,,\n",
        encoding="utf-8",
    )
    (folder / "batch-2.csv").write_text(
        APOLLO_HEADER + "Dev,Kumar,Engineering Manager,Cloudflare,,,,"
        "https://www.linkedin.com/in/dev-kumar,Bengaluru,Karnataka,India,,\n"
        # A repeat of batch-1's row must not double up.
         + "Asha,Rao,Technical Recruiter,Sarvam AI,,,,"
        "https://www.linkedin.com/in/asha-rao,Bengaluru,Karnataka,India,,\n",
        encoding="utf-8",
    )
    (folder / "notes.txt").write_text("ignored", encoding="utf-8")

    grouped = await load_apollo_contacts(folder)

    assert len(grouped) == 2
    assert sum(len(bucket) for bucket in grouped.values()) == 2

    jobs = [_job("Sarvam", "1"), _job("Cloudflare", "2")]
    jobs_with_contacts, contacts_attached = attach_apollo_contacts(jobs, grouped)
    assert (jobs_with_contacts, contacts_attached) == (2, 2)
    assert jobs[0].people[0].name == "Asha Rao"
    assert jobs[1].people[0].name == "Dev Kumar"


@pytest.mark.asyncio
async def test_empty_export_folder_yields_no_contacts_instead_of_failing(tmp_path: Path) -> None:
    folder = tmp_path / "empty"
    folder.mkdir()
    (folder / "readme.txt").write_text("nothing here", encoding="utf-8")

    assert await load_apollo_contacts(folder) == {}


@pytest.mark.asyncio
async def test_missing_export_path_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="does not exist"):
        await load_apollo_contacts(tmp_path / "nope.csv")
