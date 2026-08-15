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
