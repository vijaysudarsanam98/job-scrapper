from app.collectors.file_import import LocalJobImportCollector
from app.collectors.json_feed import AuthorizedJSONFeedCollector
from app.collectors.record_normalizer import JobFieldAliases
from app.schemas.job import JobSource


class NaukriCollector(AuthorizedJSONFeedCollector):
    """Collect from an explicitly authorized Naukri JSON feed or export endpoint."""

    source = JobSource.NAUKRI
    ats = "naukri"
    aliases = JobFieldAliases(
        external_id=("job_id", "jobId", "id", "jobid"),
        title=("title", "job_title", "jobTitle", "designation"),
        company=("company", "company_name", "companyName", "hiringCompanyName"),
        location=("location", "job_location", "jobLocation", "locations"),
        description=("description", "job_description", "jobDescription", "snippet"),
        job_url=("job_url", "jobUrl", "url", "jdURL", "jobDetailUrl"),
        apply_url=("apply_url", "applyUrl", "externalApplyUrl", "applicationUrl"),
        posted_at=("posted_at", "postedAt", "date", "createdDate", "publishedAt"),
    )


class NaukriImportCollector(LocalJobImportCollector):
    """Import a CSV, JSON, or XLSX export created by a Naukri browser extension."""

    source = JobSource.NAUKRI
    ats = "naukri"
    display_name = "Naukri"
    aliases = JobFieldAliases(
        external_id=("job_id", "jobId", "id", "jobid", "naukriJobId"),
        title=("title", "job_title", "jobTitle", "designation", "position", "positionName"),
        company=("company", "company_name", "companyName", "hiringCompanyName", "employer"),
        location=("location", "job_location", "jobLocation", "locations"),
        description=(
            "description",
            "job_description",
            "jobDescription",
            "descriptionText",
            "descriptionHtml",
            "snippet",
        ),
        job_url=(
            "job_url",
            "jobUrl",
            "url",
            "link",
            "jdURL",
            "jobDetailUrl",
            "jobLink",
        ),
        apply_url=(
            "apply_url",
            "applyUrl",
            "externalApplyUrl",
            "externalApplyLink",
            "applicationUrl",
        ),
        posted_at=(
            "posted_at",
            "postedAt",
            "date",
            "datePosted",
            "postedDate",
            "createdDate",
            "publishedAt",
        ),
    )
