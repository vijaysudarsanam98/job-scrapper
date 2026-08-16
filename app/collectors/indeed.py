from app.collectors.file_import import LocalJobImportCollector
from app.collectors.json_feed import AuthorizedJSONFeedCollector
from app.collectors.record_normalizer import JobFieldAliases
from app.schemas.job import JobSource


class IndeedCollector(AuthorizedJSONFeedCollector):
    """Collect from an explicitly authorized Indeed JSON feed or partner export endpoint."""

    source = JobSource.INDEED
    ats = "indeed"
    aliases = JobFieldAliases(
        external_id=("jobkey", "jobKey", "job_id", "jobId", "id"),
        title=("title", "job_title", "jobTitle"),
        company=("company", "company_name", "companyName"),
        location=("location", "formattedLocation", "jobLocation", "locations"),
        description=("description", "job_description", "jobDescription", "snippet"),
        job_url=("job_url", "jobUrl", "url", "viewJobLink", "publicJobPageUrl"),
        apply_url=("apply_url", "applyUrl", "externalApplyUrl", "applicationUrl"),
        posted_at=("posted_at", "postedAt", "date", "datePublished", "createdAt"),
    )


class IndeedImportCollector(LocalJobImportCollector):
    """Import a CSV, JSON, or XLSX export created by the Indeed Scraper extension."""

    source = JobSource.INDEED
    ats = "indeed"
    display_name = "Indeed"
    aliases = JobFieldAliases(
        external_id=("jobkey", "jobKey", "job_id", "jobId", "id"),
        title=("positionName", "position", "title", "job_title", "jobTitle"),
        company=("company", "company_name", "companyName", "employer"),
        location=("location", "formattedLocation", "jobLocation", "locations"),
        description=(
            "descriptionText",
            "descriptionHtml",
            "description",
            "job_description",
            "jobDescription",
            "snippet",
        ),
        job_url=("url", "job_url", "jobUrl", "viewJobLink", "publicJobPageUrl", "jobLink"),
        apply_url=(
            "externalApplyLink",
            "externalApplyUrl",
            "apply_url",
            "applyUrl",
            "applicationUrl",
        ),
        posted_at=(
            "postedAt",
            "posted_at",
            "date",
            "datePosted",
            "datePublished",
            "publishedAt",
            "createdAt",
        ),
    )
