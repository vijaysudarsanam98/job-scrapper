from app.collectors.file_import import LocalJobImportCollector
from app.collectors.record_normalizer import JobFieldAliases
from app.schemas.job import JobSource


class LinkedInImportCollector(LocalJobImportCollector):
    """Import user-provided LinkedIn job exports without automating LinkedIn."""

    source = JobSource.LINKEDIN_IMPORT
    ats = "linkedin"
    display_name = "LinkedIn"
    aliases = JobFieldAliases(
        external_id=("job_id", "jobId", "id", "linkedinJobId"),
        title=("title", "job_title", "jobTitle", "position"),
        company=("company", "company_name", "companyName", "organization"),
        location=("location", "job_location", "jobLocation"),
        description=("description", "job_description", "jobDescription", "snippet"),
        job_url=("job_url", "jobUrl", "url", "linkedin_url", "linkedinUrl", "detailUrl"),
        apply_url=("apply_url", "applyUrl", "external_apply_url", "externalApplyUrl"),
        posted_at=(
            "posted_at",
            "postedAt",
            "date",
            "publishedAt",
            "listedAt",
            "created_at",
            "createdAt",
        ),
        employment_type=("employment_type", "employmentType", "job_type", "jobType"),
        status=("job_state", "jobState", "status"),
    )
