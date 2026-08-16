from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import app.services.pipeline as pipeline_module
from app.collectors.base import CollectorBatch
from app.collectors.errors import CollectorError
from app.config.settings import Settings
from app.schemas.job import JobSource, NormalizedJob
from app.schemas.matching import RankedJob
from app.services.pipeline import (
    JobDiscoveryPipeline,
    SourceOperation,
    deduplicate_jobs,
    execute_source_operations,
    select_notification_jobs,
)


def _job(external_id: str, apply_url: str) -> NormalizedJob:
    return NormalizedJob(
        external_id=external_id,
        title="AI Engineer",
        company="Acme",
        job_url=apply_url,
        apply_url=apply_url,
        source=JobSource.GREENHOUSE,
        ats="greenhouse",
    )


def test_deduplicates_exact_source_ids_and_tracking_variants() -> None:
    jobs = [
        _job("1", "https://example.com/jobs/1?utm_source=linkedin"),
        _job("1", "https://example.com/jobs/1?utm_source=indeed"),
        _job("different-source-id", "https://example.com/jobs/1"),
        _job("2", "https://example.com/jobs/2"),
    ]

    result = deduplicate_jobs(jobs)

    assert [job.external_id for job in result] == ["1", "2"]


def test_deduplication_does_not_use_title_alone() -> None:
    jobs = [
        _job("1", "https://example.com/jobs/1"),
        _job("2", "https://example.com/jobs/2"),
    ]

    assert len(deduplicate_jobs(jobs)) == 2


def test_cross_source_duplicate_preserves_both_source_references() -> None:
    greenhouse = _job("gh-1", "https://careers.example.com/jobs/1")
    linkedin = NormalizedJob(
        external_id="li-1",
        title="AI Engineer",
        company="Acme",
        job_url="https://linkedin.com/jobs/view/li-1",
        apply_url="https://careers.example.com/jobs/1",
        source=JobSource.LINKEDIN_IMPORT,
        ats="linkedin",
    )

    result = deduplicate_jobs([greenhouse, linkedin])

    assert len(result) == 1
    assert {reference.source for reference in result[0].source_references} == {
        JobSource.GREENHOUSE,
        JobSource.LINKEDIN_IMPORT,
    }


@pytest.mark.asyncio
async def test_source_failure_does_not_cancel_successful_source() -> None:
    successful_job = _job("greenhouse-1", "https://example.com/jobs/greenhouse-1")

    async def collect_successfully() -> CollectorBatch:
        return CollectorBatch(
            source=JobSource.GREENHOUSE,
            identifier="acme",
            jobs=[successful_job],
        )

    async def fail() -> CollectorBatch:
        raise CollectorError(
            source=JobSource.INDEED,
            message="indeed feed returned HTTP 403",
            status_code=403,
        )

    results = await execute_source_operations(
        [
            SourceOperation(JobSource.GREENHOUSE, "acme", collect_successfully),
            SourceOperation(JobSource.INDEED, "indeed-feed", fail),
        ],
        max_concurrency=2,
    )

    statuses = [status for status, _ in results]
    jobs = [job for _, source_jobs in results for job in source_jobs]
    assert statuses[0].healthy is True
    assert statuses[1].healthy is False
    assert statuses[1].status_code == 403
    assert jobs == [successful_job]


@pytest.mark.asyncio
async def test_local_extension_files_take_precedence_and_keep_paths_isolated(
    tmp_path: Path,
) -> None:
    naukri_export = tmp_path / "naukri.csv"
    indeed_export = tmp_path / "indeed.json"
    naukri_export.write_text(
        "Job Title,Company,Job URL,Posted Date\n"
        "AI Engineer,Naukri Co,https://www.naukri.com/job-listings/nk-1,2026-08-15\n",
        encoding="utf-8",
    )
    indeed_export.write_text(
        '[{"Position Name":"ML Engineer","Company":"Indeed Co",'
        '"URL":"https://in.indeed.com/viewjob?jk=in-1",'
        '"publishedAt":"2026-08-15"}]',
        encoding="utf-8",
    )
    settings = Settings(
        enabled_sources="naukri,indeed",
        notification_locations="",
        naukri_import_path=naukri_export,
        indeed_import_path=indeed_export,
        naukri_feed_url="https://feeds.example.test/naukri",
        indeed_feed_url="https://feeds.example.test/indeed",
    )

    result = await JobDiscoveryPipeline(
        settings, now=lambda: datetime(2026, 8, 16, tzinfo=UTC)
    ).run()

    assert all(status.healthy for status in result.source_statuses)
    assert [status.identifier for status in result.source_statuses] == [
        str(naukri_export),
        str(indeed_export),
    ]
    assert {ranked.job.source for ranked in result.jobs} == {
        JobSource.NAUKRI,
        JobSource.INDEED,
    }


@pytest.mark.asyncio
async def test_email_is_capped_at_fifty_jobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export = tmp_path / "linkedin.csv"
    rows = [
        f"AI Engineer {index},Acme,https://linkedin.com/jobs/view/{index},2026-08-15"
        for index in range(60)
    ]
    export.write_text("Title,Company,Job URL,Created At\n" + "\n".join(rows), encoding="utf-8")
    sent: dict[str, Any] = {}

    class FakeSender:
        def __init__(self, **_: Any) -> None:
            pass

        async def send(self, **kwargs: Any) -> None:
            sent.update(kwargs)

    monkeypatch.setattr(pipeline_module, "SMTPEmailSender", FakeSender)
    settings = Settings(
        enabled_sources="linkedin",
        notification_locations="",
        linkedin_import_path=export,
        smtp_host="smtp.example.test",
        email_from="jobs@example.test",
        email_recipients="candidate@example.test",
        notification_min_jobs=20,
        notification_max_jobs=50,
    )

    result = await JobDiscoveryPipeline(
        settings, now=lambda: datetime(2026, 8, 16, tzinfo=UTC)
    ).run(send_email=True)

    assert len(result.jobs) == 60
    assert result.email_sent is True
    assert result.jobs_emailed == 50
    assert sent["subject"] == "Recent full-time AI engineering jobs: 50"
    assert "50 of 60 jobs in this run" in sent["plain_body"]


@pytest.mark.asyncio
async def test_zero_notification_max_sends_every_eligible_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export = tmp_path / "linkedin.csv"
    rows = [
        f"AI Engineer {index},Acme,https://linkedin.com/jobs/view/{index},2026-08-15"
        for index in range(60)
    ]
    export.write_text("Title,Company,Job URL,Created At\n" + "\n".join(rows), encoding="utf-8")
    sent: dict[str, Any] = {}

    class FakeSender:
        def __init__(self, **_: Any) -> None:
            pass

        async def send(self, **kwargs: Any) -> None:
            sent.update(kwargs)

    monkeypatch.setattr(pipeline_module, "SMTPEmailSender", FakeSender)
    settings = Settings(
        enabled_sources="linkedin",
        notification_locations="",
        linkedin_import_path=export,
        smtp_host="smtp.example.test",
        email_from="jobs@example.test",
        email_recipients="candidate@example.test",
        notification_min_jobs=20,
        notification_max_jobs=0,
    )

    result = await JobDiscoveryPipeline(
        settings, now=lambda: datetime(2026, 8, 16, tzinfo=UTC)
    ).run(send_email=True)

    assert result.email_sent is True
    assert result.jobs_emailed == 60
    assert sent["subject"] == "Recent full-time AI engineering jobs: 60"
    assert "60 jobs in this run" in sent["plain_body"]


@pytest.mark.asyncio
async def test_email_waits_for_minimum_job_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export = tmp_path / "linkedin.csv"
    export.write_text(
        "Title,Company,Job URL,Created At\n"
        "AI Engineer,Acme,https://linkedin.com/jobs/view/1,2026-08-15\n",
        encoding="utf-8",
    )

    class UnexpectedSender:
        def __init__(self, **_: Any) -> None:
            raise AssertionError("email sender should not be created below the minimum")

    monkeypatch.setattr(pipeline_module, "SMTPEmailSender", UnexpectedSender)
    settings = Settings(
        enabled_sources="linkedin",
        notification_locations="",
        linkedin_import_path=export,
        smtp_host="smtp.example.test",
        email_from="jobs@example.test",
        email_recipients="candidate@example.test",
        notification_min_jobs=20,
        notification_max_jobs=50,
    )

    result = await JobDiscoveryPipeline(
        settings, now=lambda: datetime(2026, 8, 16, tzinfo=UTC)
    ).run(send_email=True)

    assert result.email_sent is False
    assert result.jobs_emailed == 0
    assert result.email_skipped_reason == "found 1 eligible jobs; minimum is 20"


@pytest.mark.asyncio
async def test_pipeline_attaches_stateless_people_research(tmp_path: Path) -> None:
    export = tmp_path / "linkedin.csv"
    export.write_text(
        "Title,Company,Job URL,Created At\n"
        "AI Engineer,Acme,https://linkedin.com/jobs/view/1,2026-08-15\n",
        encoding="utf-8",
    )
    research = tmp_path / "apollo-people.json"
    research.write_text(
        """{
          "schema_version": 1,
          "jobs": [{
            "job_url": "https://linkedin.com/jobs/view/1",
            "company": "Acme",
            "job_title": "AI Engineer",
            "contacts": [{
              "name": "Ada Recruiter",
              "title": "Technical Recruiter",
              "organization": "Acme",
              "contact_type": "recruiter",
              "linkedin_url": "https://linkedin.com/in/ada-recruiter",
              "why_relevant": "Recruits for the AI organization.",
              "research_summary": "Public profile identifies current role at Acme.",
              "confidence": "high",
              "message_draft": "Hi Ada, I am interested in this AI role."
            }]
          }]
        }""",
        encoding="utf-8",
    )
    settings = Settings(
        enabled_sources="linkedin",
        notification_locations="",
        linkedin_import_path=export,
    )

    result = await JobDiscoveryPipeline(
        settings, now=lambda: datetime(2026, 8, 16, tzinfo=UTC)
    ).run(people_research_path=research)

    assert result.jobs_with_contacts == 1
    assert result.contacts_attached == 1
    assert result.jobs[0].people[0].name == "Ada Recruiter"


def test_notification_limit_balances_sources() -> None:
    jobs = [
        RankedJob(job=_job(str(index), f"https://example.com/greenhouse/{index}"))
        for index in range(5)
    ]
    jobs.extend(
        RankedJob(
            job=NormalizedJob(
                external_id=f"ashby-{index}",
                title="AI Engineer",
                company="Acme",
                job_url=f"https://example.com/ashby/{index}",
                apply_url=f"https://example.com/ashby/{index}",
                source=JobSource.ASHBY,
                ats="ashby",
            )
        )
        for index in range(2)
    )

    selected = select_notification_jobs(jobs, limit=4)

    assert [item.job.source for item in selected] == [
        JobSource.GREENHOUSE,
        JobSource.ASHBY,
        JobSource.GREENHOUSE,
        JobSource.ASHBY,
    ]


def test_unlimited_notification_order_still_interleaves_sources() -> None:
    jobs = [
        RankedJob(job=_job(str(index), f"https://example.com/greenhouse/{index}"))
        for index in range(3)
    ]
    jobs.extend(
        RankedJob(
            job=NormalizedJob(
                external_id=f"ashby-{index}",
                title="AI Engineer",
                company="Acme",
                job_url=f"https://example.com/ashby/{index}",
                apply_url=f"https://example.com/ashby/{index}",
                source=JobSource.ASHBY,
                ats="ashby",
            )
        )
        for index in range(2)
    )

    selected = select_notification_jobs(jobs, limit=len(jobs))

    assert [item.job.source for item in selected] == [
        JobSource.GREENHOUSE,
        JobSource.ASHBY,
        JobSource.GREENHOUSE,
        JobSource.ASHBY,
        JobSource.GREENHOUSE,
    ]


@pytest.mark.asyncio
async def test_apollo_contacts_are_attached_and_rendered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export = tmp_path / "linkedin.csv"
    export.write_text(
        "Title,Company Name,Detail URL,Created At\n"
        "AI Engineer,Acme,https://www.linkedin.com/jobs/view/1/,2026-08-15\n",
        encoding="utf-8",
    )

    class FakeApolloClient:
        def __init__(self, **_: Any) -> None:
            self.searches = 0

        async def __aenter__(self) -> "FakeApolloClient":
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def search_people(self, *, organization: str, titles: Any, locations: Any = ()):
            self.searches += 1
            title = "Technical Recruiter" if "recruiter" in titles else "Engineering Manager"
            name = "Asha Rao" if "recruiter" in titles else "Dev Kumar"
            return [_FakePerson(name=name, title=title, organization=organization)]

    monkeypatch.setattr(pipeline_module, "ApolloPeopleClient", FakeApolloClient)

    settings = Settings(
        enabled_sources="linkedin",
        notification_locations="",
        linkedin_import_path=export,
        apollo_api_key="test-key",
        apollo_auto_research=True,
    )
    result = await JobDiscoveryPipeline(
        settings, now=lambda: datetime(2026, 8, 16, tzinfo=UTC)
    ).run()

    assert result.contacts_attached == 2
    assert result.jobs_with_contacts == 1

    html_body, plain_body = pipeline_module.render_jobs_email(
        result.jobs,
        generated_at=datetime(2026, 8, 16, tzinfo=UTC),
        total_jobs=len(result.jobs),
    )
    assert "People to contact" in html_body
    assert "Asha Rao" in html_body
    assert "Dev Kumar" in html_body
    assert "People to contact:" in plain_body


class _FakePerson:
    def __init__(self, *, name: str, title: str, organization: str) -> None:
        self.name = name
        self.title = title
        self.organization = organization
        self.linkedin_url = f"https://www.linkedin.com/in/{name.lower().replace(' ', '-')}"
        self.location = "Bengaluru, Karnataka, India"
        self.organization_url = "https://acme.example.com"


def test_blank_path_settings_are_treated_as_unset() -> None:
    settings = Settings(
        naukri_import_path="",
        indeed_import_path="   ",
        people_research_path="",
        apollo_export_path="",
    )

    assert settings.naukri_import_path is None
    assert settings.indeed_import_path is None
    assert settings.people_research_path is None
    assert settings.apollo_export_path is None
