from app.collectors.file_import import LocalJobImportCollector
from app.collectors.record_normalizer import JobFieldAliases
from app.schemas.job import JobSource

COMMON_BOARD_ALIASES = JobFieldAliases(
    external_id=(
        "id",
        "job_id",
        "jobId",
        "posting_id",
        "postingId",
        "external_id",
    ),
    title=("title", "job_title", "jobTitle", "position", "positionName", "role", "name"),
    company=(
        "company",
        "company_name",
        "companyName",
        "employer",
        "employerName",
        "organization",
        "startup",
    ),
    location=(
        "location",
        "job_location",
        "jobLocation",
        "locations",
        "city",
        "workplace",
    ),
    description=(
        "description",
        "job_description",
        "jobDescription",
        "descriptionText",
        "descriptionHtml",
        "snippet",
        "summary",
    ),
    job_url=(
        "job_url",
        "jobUrl",
        "url",
        "link",
        "jobLink",
        "detailUrl",
        "postingUrl",
    ),
    apply_url=(
        "apply_url",
        "applyUrl",
        "applicationUrl",
        "externalApplyUrl",
        "externalApplyLink",
        "applyLink",
    ),
    posted_at=(
        "posted_at",
        "postedAt",
        "datePosted",
        "postedDate",
        "publishedAt",
        "createdAt",
        "date",
    ),
    employment_type=(
        "employment_type",
        "employmentType",
        "job_type",
        "jobType",
        "work_type",
    ),
    status=("status", "job_status", "jobStatus", "job_state", "jobState"),
)


class WellfoundImportCollector(LocalJobImportCollector):
    source = JobSource.WELLFOUND
    ats = "wellfound"
    display_name = "Wellfound"
    aliases = COMMON_BOARD_ALIASES


class YCJobsImportCollector(LocalJobImportCollector):
    source = JobSource.YC_JOBS
    ats = "yc_jobs"
    display_name = "YC Work at a Startup"
    aliases = COMMON_BOARD_ALIASES


class InstahyreImportCollector(LocalJobImportCollector):
    source = JobSource.INSTAHYRE
    ats = "instahyre"
    display_name = "Instahyre"
    aliases = COMMON_BOARD_ALIASES


class CutshortImportCollector(LocalJobImportCollector):
    source = JobSource.CUTSHORT
    ats = "cutshort"
    display_name = "Cutshort"
    aliases = COMMON_BOARD_ALIASES


class HiristImportCollector(LocalJobImportCollector):
    source = JobSource.HIRIST
    ats = "hirist"
    display_name = "Hirist"
    aliases = COMMON_BOARD_ALIASES
