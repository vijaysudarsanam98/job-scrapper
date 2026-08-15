from app.schemas.job import JobSource, NormalizedJob
from app.services.pipeline import deduplicate_jobs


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
