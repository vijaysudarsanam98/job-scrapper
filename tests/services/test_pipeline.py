from pathlib import Path

import pytest

from app.collectors.base import CollectorBatch
from app.collectors.errors import CollectorError
from app.config.settings import Settings
from app.schemas.job import JobSource, NormalizedJob
from app.services.pipeline import (
    JobDiscoveryPipeline,
    SourceOperation,
    deduplicate_jobs,
    execute_source_operations,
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
        "Job Title,Company,Job URL\n"
        "AI Engineer,Naukri Co,https://www.naukri.com/job-listings/nk-1\n",
        encoding="utf-8",
    )
    indeed_export.write_text(
        '[{"Position Name":"ML Engineer","Company":"Indeed Co",'
        '"URL":"https://in.indeed.com/viewjob?jk=in-1"}]',
        encoding="utf-8",
    )
    settings = Settings(
        enabled_sources="naukri,indeed",
        naukri_import_path=naukri_export,
        indeed_import_path=indeed_export,
        naukri_feed_url="https://feeds.example.test/naukri",
        indeed_feed_url="https://feeds.example.test/indeed",
    )

    result = await JobDiscoveryPipeline(settings).run()

    assert all(status.healthy for status in result.source_statuses)
    assert [status.identifier for status in result.source_statuses] == [
        str(naukri_export),
        str(indeed_export),
    ]
    assert {ranked.job.source for ranked in result.jobs} == {
        JobSource.NAUKRI,
        JobSource.INDEED,
    }
