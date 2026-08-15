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
